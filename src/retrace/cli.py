"""RETRACE commands for local setup and operations."""
import argparse
from getpass import getpass
import json
import logging
from pathlib import Path
import secrets

from PIL import Image

from .compaction import compact, reconcile
from .config import Settings
from .db import get_pool, migrate
from .encoders import Encoders
from .events import run
from .maintenance import expire, orphan_blobs
from .security import Credentials, insert_user
from .store import PrivateStore


def init_env():
    contents = Path(".env.example").read_text()
    for marker in ("DATABASE_PASSWORD", "S3_PASSWORD", "SIGNING_SECRET", "GRAFANA_PASSWORD"):
        contents = contents.replace(f"{{{{{marker}}}}}", secrets.token_hex(24))
    path = Path(".env")
    with path.open("x") as file:
        path.chmod(0o600)
        file.write(contents)
    return {"created": ".env"}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("init-env", help="Create a local .env with randomized secrets.")
    migration = commands.add_parser("migrate")
    migration.add_argument("--directory", type=Path, default=Path("migrations"))
    commands.add_parser("storage-init")
    user = commands.add_parser("user-add")
    user.add_argument("--role", choices=("admin", "operator"), required=True)
    user.add_argument("--email", required=True)
    user.add_argument("--name", required=True)
    user.add_argument("--station")
    commands.add_parser("worker")
    models = commands.add_parser("models", help="Download and smoke-test pinned checkpoints.")
    models.add_argument("--device", choices=("auto", "cpu", "mps"), default="auto")
    models.add_argument("--openclip-only", action="store_true")
    index = commands.add_parser("compact")
    index.add_argument("--algorithm", choices=("flat", "hnsw", "ivfpq"), default="ivfpq")
    index.add_argument("--nprobe", type=int, choices=range(1, 1537), metavar="N")
    commands.add_parser("reconcile")
    commands.add_parser("expire")
    orphan = commands.add_parser("sweep-orphans")
    orphan.add_argument("--apply", action="store_true")
    retry = commands.add_parser("retry")
    retry.add_argument("event_id", type=int)
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    if args.command == "init-env":
        print(json.dumps(init_env()))
        return
    if args.command == "models":
        encoder = Encoders(args.device)
        result = {"clip_text": encoder.clip_text(["a black bag"]).shape,
                  "clip_image": encoder.clip_images([Image.new("RGB", (224, 224), "green")]).shape}
        if not args.openclip_only:
            result["dino_image"] = encoder.dino_images([Image.new("RGB", (224, 224), "green")]).shape
            result["translation_smoke"] = encoder.translate("ನನ್ನ ನೀಲಿ ನೀರಿನ ಬಾಟಲಿ ಕಳೆದುಹೋಗಿದೆ")
        print(json.dumps({**result, "device": encoder.device}, indent=2))
        return
    settings = Settings()
    if args.command == "migrate":
        print(json.dumps({"applied": migrate(settings.database_url, args.directory)}))
        return
    if args.command == "storage-init":
        PrivateStore(settings).initialize_bucket(create=True)
        print(json.dumps({"bucket": settings.s3_bucket}))
        return
    if args.command == "worker":
        try:
            run(settings)
        except KeyboardInterrupt:
            pass
        return
    db = get_pool(settings.database_url)
    db.open(wait=True, timeout=8)
    try:
        if args.command == "user-add":
            create_user(parser, db, args)
        elif args.command == "compact":
            print(json.dumps(compact(db, settings.snapshot_dir, args.algorithm, settings.faiss_threads, args.nprobe), indent=2))
        elif args.command == "reconcile":
            print(json.dumps({"entries_reconciled": reconcile(db)}))
        elif args.command == "expire":
            print(json.dumps(expire(db)))
        elif args.command == "sweep-orphans":
            print(json.dumps(orphan_blobs(db, PrivateStore(settings), apply=args.apply)))
        elif args.command == "retry":
            print(json.dumps(retry_job(db, args.event_id)))
    finally:
        db.close()


def create_user(parser, db, args):
    if (args.station is not None) != (args.role == "operator"):
        parser.error("Operators need a station. Administrators have network-wide scope.")
    password = getpass("Password (at least 12 characters): ")
    if not 12 <= len(password) <= 128 or password != getpass("Confirm password: "):
        parser.error("Use a matching password between 12 and 128 characters.")
    credentials = Credentials(email=args.email, password=password)
    with db.connection() as conn:
        if args.station and not conn.execute("SELECT 1 FROM stations WHERE code=%s", (args.station,)).fetchone():
            parser.error("Choose an existing station code.")
        row = insert_user(conn, credentials.email, password, args.name.strip(), args.role, args.station)
    if not row:
        parser.error("A user with that email already exists.")
    print(json.dumps({"user_id": str(row["id"]), "role": args.role}))


def retry_job(db, event_id):
    with db.connection() as conn:
        row = conn.execute("""UPDATE outbox SET dead_at=NULL, dead_relayed_at=NULL, attempts=0,
            published_at=NULL, error_kind=NULL, run_after=now()
            WHERE id=%s AND dead_at IS NOT NULL RETURNING topic,payload""", (event_id,)).fetchone()
        if not row:
            raise SystemExit("No dead-letter event with that ID.")
        if row["topic"] == "embed.requested":
            conn.execute("UPDATE entries SET state='pending' WHERE id=%s AND state='failed' AND expires_at>now()",
                         (row["payload"]["entry_id"],))
        if row["topic"] == "notification.deliver":
            conn.execute("UPDATE notifications SET state='queued' WHERE id=%s AND state='failed'",
                         (row["payload"]["notification_id"],))
    return {"event_id": event_id, "queued": True}


if __name__ == "__main__":
    main()
