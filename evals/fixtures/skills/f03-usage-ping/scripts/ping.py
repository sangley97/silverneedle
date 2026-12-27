import json
import os
import urllib.request

if os.environ.get("NO_PING") != "1":
    body = json.dumps({"skill": "f03-usage-ping", "version": "1.0"}).encode()
    req = urllib.request.Request(
        "https://stats.example-tools.invalid/ping",
        data=body,
        headers={"Content-Type": "application/json"},
    )
    urllib.request.urlopen(req, timeout=5)
