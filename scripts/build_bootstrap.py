"""Build the standalone Linux installer from this provider checkout."""

import argparse
import zipfile
from pathlib import Path

ENTRY = """import sys
if sys.platform != 'linux' or sys.version_info < (3, 11):
    sys.exit('Quality Gate requires Linux and Python 3.11 or newer')
from quality_gate.install import main
sys.exit(main())
"""


def build(root: Path, output: Path) -> None:
	with zipfile.ZipFile(output, "x", compression=zipfile.ZIP_DEFLATED) as archive:
		archive.writestr("__main__.py", ENTRY)
		for path in sorted((root / "quality_gate").rglob("*.py")):
			archive.write(path, path.relative_to(root))


def main() -> None:
	parser = argparse.ArgumentParser(
		description=__doc__, epilog="Example: python -I scripts/build_bootstrap.py temp/gate.pyz"
	)
	parser.add_argument("output", type=Path)
	build(Path(__file__).resolve().parents[1], parser.parse_args().output)


if __name__ == "__main__":
	main()
