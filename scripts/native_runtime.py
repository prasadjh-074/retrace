"""Unify wheel-bundled OpenMP libraries inside the active Apple Silicon venv."""
import os
from pathlib import Path
import platform
import subprocess
import sys
import sysconfig


def main():
    if platform.system() != "Darwin" or platform.machine() != "arm64":
        return
    if sys.prefix == sys.base_prefix:
        raise SystemExit("Run this script from the RETRACE virtual environment.")
    packages = Path(sysconfig.get_path("platlib"))
    runtime = packages / "torch/lib/libomp.dylib"
    if not runtime.is_file():
        raise SystemExit("Install the pinned PyTorch wheel first.")
    for relative in ("faiss/.dylibs/libomp.dylib", "sklearn/.dylibs/libomp.dylib"):
        target = packages / relative
        if target.is_symlink() and target.resolve() == runtime.resolve():
            continue
        if target.is_file():
            backup = target.with_name("libomp.retrace-original.dylib")
            if not backup.exists():
                target.rename(backup)
            else:
                target.unlink()
            target.symlink_to(os.path.relpath(runtime, target.parent))
    lightgbm = packages / "lightgbm/lib/lib_lightgbm.dylib"
    if lightgbm.exists():
        dependencies = subprocess.check_output(["otool", "-L", lightgbm], text=True)
        if "@rpath/libomp.dylib" in dependencies:
            subprocess.run(["install_name_tool", "-change", "@rpath/libomp.dylib",
                            "@loader_path/../../torch/lib/libomp.dylib", lightgbm], check=True)
            subprocess.run(["codesign", "--force", "--sign", "-", lightgbm], check=True)
    subprocess.run([sys.executable, "-c", """
import faiss
faiss.omp_set_num_threads(2)
import torch
import sklearn
import lightgbm
assert torch.ones(2).sum().item() == 2
"""], check=True)


if __name__ == "__main__":
    main()
