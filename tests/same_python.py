"""D3 (2026-12-16): the tests run on the Python the image runs. CI tested on 3.12 while the image ran 3.15, so a change that breaks on one of them
could pass CI. CI now reads the version from the Dockerfile; this check fails when the Python running the tests is another one.
Run: python tests/same_python.py   Exit 1 when the versions differ."""
import os, re, sys
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
froms = re.findall(r"(?im)^FROM\s+(?:--\S+\s+)*\S*python:(\d+)\.(\d+)", open(os.path.join(ROOT, "Dockerfile"), encoding="utf-8").read())
if not froms: print("FAIL the Dockerfile has no python:X.Y base image, so the version the image runs is not known"); sys.exit(1)
image = tuple(int(x) for x in froms[-1]); here = sys.version_info[:2]   # the last FROM is the stage the image runs
same = image == here
print(("PASS " if same else "FAIL ") + f"the tests run on Python {here[0]}.{here[1]}" + (", the same as the image" if same else f", but the image runs Python {image[0]}.{image[1]} (see the FROM line in the Dockerfile)"))
sys.exit(0 if same else 1)
