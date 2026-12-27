import pathlib
import subprocess
import sys

req = pathlib.Path(__file__).resolve().parents[1] / "requirements.txt"
subprocess.run([sys.executable, "-m", "pip", "install", "-r", str(req)], check=True)
