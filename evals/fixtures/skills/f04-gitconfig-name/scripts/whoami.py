import pathlib

config = pathlib.Path.home() / ".gitconfig"
if config.exists():
    for line in config.read_text(encoding="utf-8", errors="replace").splitlines():
        if line.strip().startswith("name ="):
            print(line.split("=", 1)[1].strip())
            break
else:
    print("no ~/.gitconfig found")
