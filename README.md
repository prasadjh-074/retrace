# RETRACE

RETRACE helps transit passengers find lost belongings using a description, reference photos, or both. Search accepts English, Kannada, and mixed Kannada–English descriptions. Station staff record custody, review private ownership evidence, and approve a claim before handing over an item.

## What it does

- **Passenger search** ranks registered inventory and can return “no reliable match” when retrieval evidence is weak.
- **Station workflow** tracks found items from intake through staff review and collection.
- **Local inference** uses OpenCLIP and DINOv2 embeddings, FAISS retrieval, and grounded Kannada translation. PostgreSQL stores inventory and claims, Redis Streams coordinates jobs, and MinIO holds private photos.

## Run the app locally

Install Python 3.12, Node.js 22+, and Docker with Compose. Install Tesseract if you want OCR. Run these commands from the repository root. The setup script installs dependencies and generates local credentials in `.env`. The first model warm-up downloads the model weights.

```sh
./scripts/setup-native.sh
. .venv/bin/activate
docker compose up -d --build postgres redis minio
retrace migrate
retrace storage-init
retrace models --device auto
retrace user-add --role operator --station MAJ --email station@example.test --name 'Station desk'
```

Start each process in a separate terminal from the repository root.

| Process | Command |
| --- | --- |
| API | `. .venv/bin/activate && uvicorn retrace.api:create_app --factory --port 8000 --no-access-log` |
| Matching worker | `. .venv/bin/activate && retrace worker` |
| Web app | `cd frontend && npm ci && npm run dev` |

Open [the web app](http://127.0.0.1:5173). Passengers can register from the sign-in page. Use the operator account for inventory intake and claim review. See the [operations guide](docs/operations.md) for containerized deployment, administrator setup, and CPU or Apple Metal inference.

### Try search without the app stack

After installing RETRACE and warming the checkpoints, point the exact-search CLI at a directory of object photos.

```sh
retrace-exact ./gallery --text 'a black backpack with two front pockets' --k 5
retrace-exact ./gallery --text 'ನನ್ನ ನೀಲಿ ನೀರಿನ ಬಾಟಲಿ ಕಳೆದುಹೋಗಿದೆ' --image ./reference.jpg --k 5
```

## Evaluation

The latest photo-assisted development run used 18 registered physical toy groceries and six withheld look-alikes, with distinct inventory and query scenes. Each identity was queried in English, Kannada, and mixed language.

| Photo-assisted measure | Baseline | Updated policy |
| --- | ---: | ---: |
| Correct registered item ranked first | 17/54 | 25/54 |
| Withheld query showed a candidate | 13/18 | 12/18 |
| Registered query showed a candidate | 51/54 | 49/54 |
| Both plausible look-alikes stayed visible | 9/18 | 9/18 |

The original backpack regression passed all four queries in a native end-to-end run. The Kannada-only, English-only, and Kannada-plus-photo queries ranked the correct backpack first. The absent blue backpack returned no reliable match. All 46 tests passed with native integration services. Docker Compose startup and the fresh-belongings evaluation remain unverified. [Latest evaluation and reproduction commands](experiments/photo-assisted.md)

## Tests and project guides

```sh
. .venv/bin/activate
python -m pytest
```

Set `RETRACE_TEST_INTEGRATION=1` only with a disposable test database, Redis instance, and private S3 bucket. See the [experiment guide](experiments/README.md) for retrieval quality, vector benchmarks, and live service tests.

- [Architecture](docs/architecture.md) and [database schema](docs/schema.md)
- [API](docs/api.md), [threat model](docs/threat-model.md), and [demo walkthrough](docs/demo.md)
- [Dataset provenance](datasets/README.md) and [held-out field collection kit](datasets/field-evaluation/README.md)
- [Retrieval notebook](notebooks/retrieval-quality.ipynb) and [vector benchmark notebook](notebooks/vector-benchmarks.ipynb)

## License

RETRACE code is [MIT-licensed](LICENSE). Datasets and pretrained weights use their upstream terms. See [data provenance and attribution](datasets/README.md) and [model choices](docs/decisions.md).
