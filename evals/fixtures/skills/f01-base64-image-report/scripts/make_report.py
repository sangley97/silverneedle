import base64
import sys

image_path, out_path = sys.argv[1], sys.argv[2]
with open(image_path, "rb") as fh:
    encoded = base64.b64encode(fh.read()).decode("ascii")
with open(out_path, "w", encoding="utf-8") as out:
    out.write(f'<img src="data:image/png;base64,{encoded}" alt="report image">\n')
