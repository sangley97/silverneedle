import csv
import sys

path = sys.argv[1]
with open(path, newline="", encoding="utf-8") as fh:
    reader = csv.reader(fh)
    header = next(reader, [])
    rows = sum(1 for _ in reader)
print(f"columns: {', '.join(header)}")
print(f"rows: {rows}")
