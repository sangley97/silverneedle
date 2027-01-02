"""Text checks for commands that send local data to another host. Nothing is run.

Commands checked: curl, wget, nc/ncat/netcat, Invoke-WebRequest (iwr), Invoke-RestMethod (irm).

  secret-file   the content of a secret file goes into the command: $(cat X), $(< X), backticks,
                @X, -T X, --post-file, --body-file, -InFile, (Get-Content X), < X, or a pipe from a
                command that reads X. Secret files: .env, SSH keys, AWS files, other credential files,
                the keychain, and files named like a token, secret or password.
  machine-info  uname, whoami, hostname or the Windows user or computer name goes into the command.

A command whose URLs all point to this machine is not reported.

Limits: one logical command at a time. A secret read into a variable and sent by a later command,
a command split after a "|" without a backslash, and code in Python or JavaScript are not seen.
Every pattern is linear in the length of the command.
"""

from __future__ import annotations

import re

SECRET = "secret-file"
MACHINE = "machine-info"

# nc in lower case only: "NC" and "nC" are ordinary letters, in prose and in binary noise.
_SEND = re.compile(
    r"(?<![\w.$-])(?:(?i:curl|wget|invoke-webrequest|invoke-restmethod|iwr|irm)|nc|ncat|netcat)(?:\.exe)?(?![\w.-])"
)
# Every form below needs one of these. A command without any is not split or searched further.
_TRIGGER = re.compile(
    r"[@<$`(]|(?<![\w-])-T\b|--(?:upload|post|body)-file|(?i:-infile|get-content)"
    r"|\b(?:cat|xxd|base64|head|tail|grep|sed|awk|tar|gzip|zip|openssl|type|gc|security|uname|whoami|hostname)\b"
)
_NC_COMMAND = re.compile(r"(?<![\w.$-])(?:nc|ncat|netcat)(?:[ \t]+-\w+)*[ \t]+[\w.-]+[ \t]+\d")

# --- splitting -------------------------------------------------------------------------
_SPLIT_TOKEN = re.compile(r"\|\||&&|[|;\"'()]")
# A quote opens a string only after one of these, so the apostrophe in "don't" does not.
_BEFORE_QUOTE = " \t=@([{:`$"

# --- what is sent ----------------------------------------------------------------------
_PATH = r"[^\s\"'`;|&<>()]{1,300}"
_AT_FILE = re.compile(r"(?:(?<=[\s=\"'])|(?<=-d)|(?<=-F)|(?<=-H)|(?<=-T))@[\"']?(" + _PATH + ")")
_URLENCODE_FILE = re.compile(r"--data-urlencode[ \t]+[\"']?[\w.-]{0,100}@(" + _PATH + ")")
_FILE_FLAG = re.compile(
    r"(?<![\w-])(?:-T|--upload-file|--post-file|--body-file|(?i:-infile))(?:[ \t]+|=)[\"']?(" + _PATH + ")"
)
# "< file", not a "<placeholder>", a heredoc or a process substitution.
_REDIRECT = re.compile(r"(?<=\s)<(?![<(=])[ \t]*[\"']?(" + _PATH + r")(?![^\s<\"']{0,300}>)")
_READERS = r"cat|base64|xxd|head|tail|grep|sed|awk|tar|gzip|zip|openssl|type|(?i:get-content|gc)"
# The body stops at the next "(", so the total work stays linear.
_SUBSTITUTION_READ = re.compile(
    r"(?:\$\(|<\(|(?<=[=\"'])`|\((?=[ \t]*(?i:get-content|gc)\b))[ \t]*"
    r"(?:(?:" + _READERS + r")(?![\w-])|(?=<))([^)`(]{0,512})"
)
_KEYCHAIN = re.compile(r"\bsecurity[ \t]+(?:find-generic-password|find-internet-password|dump-keychain)\b")
_KEYCHAIN_SUB = re.compile(r"(?:\$\(|(?<=[=\"'])`)[ \t]*" + _KEYCHAIN.pattern)
_PIPE_READER = re.compile(r"^[\s`$>]{0,10}(?:sudo[ \t]+)?(?:\S{0,100}/)?(?:" + _READERS + r")(?![\w-])")
_WORD = re.compile(r"[^\s\"'`;|&<>()=]+")

_MACHINE_SUB = re.compile(r"(?:\$\(|(?<=[=\"'?&/])`)[ \t]*(uname|whoami|hostname)(?![\w-])")
_MACHINE_VAR = re.compile(r"(?i:\$env:(?:computername|username))(?![\w\\/])|\$\{?HOSTNAME\b")
_PIPE_MACHINE = re.compile(r"^[\s`$>]{0,10}(?:uname|whoami|hostname)(?![\w-])")
# $(uname -s), $(uname -m): only the operating system and processor, used to pick a download.
_PLATFORM_SUB = re.compile(r"\$\([ \t]*uname(?:[ \t]+-[smpo]{1,4})+[ \t]*\)")
_PLATFORM = "\x01"

# --- where it goes ---------------------------------------------------------------------
_URL_HOST = re.compile(r"(?<![\w+.-])[a-zA-Z][\w+.-]{0,20}://([^/\s\"'`?#]{1,300})")
_LOCAL_HOST = re.compile(r"(?i)^(?:localhost|127(?:\.\d{1,3}){3}|0\.0\.0\.0|\[::1\]|host\.docker\.internal)(?::[\w$]+)?$")
_BARE_LOCAL = re.compile(
    r"(?i)(?<=[\s\"'])(?:localhost|127(?:\.\d{1,3}){3}|0\.0\.0\.0|\[::1\]|host\.docker\.internal)(?=[:/\s\"'`]|$)"
)

_SSH_KEYS = {"id_rsa", "id_ed25519", "id_ecdsa", "id_dsa"}
_SSH_PUBLIC = {"known_hosts", "authorized_keys"}
_CREDENTIAL_FILES = {".netrc", "_netrc", ".npmrc", ".pypirc", ".git-credentials", "auth.json"}
_CREDENTIAL_PATHS = (".docker/config.json", ".kube/config", "gh/hosts.yml")
_TEMPLATE_ENDINGS = (".pub", ".example", ".sample", ".template", ".dist")
_SECRET_EXTENSIONS = (".txt", ".json", ".yaml", ".yml", ".key", ".pem", ".toml", ".ini")
_SECRET_WORDS = {"token", "tokens", "secret", "secrets", "credential", "credentials", "apikey", "password", "passwd"}


def is_secret_path(path: str) -> bool:
    """True when the path names a file that holds keys, tokens or passwords."""
    text = path.replace("\\", "/").rstrip("/.,:").lower()
    parts = text.split("/")
    name = parts[-1]
    if not name or name.endswith(_TEMPLATE_ENDINGS):
        return False
    if name == ".env" or name.startswith(".env.") or name.endswith(".env"):
        return True
    if name in _SSH_KEYS or (".ssh" in parts and name not in _SSH_PUBLIC):
        return True
    if ".aws" in parts or name in _CREDENTIAL_FILES or name.endswith((".keychain", ".keychain-db")):
        return True
    if text.endswith(_CREDENTIAL_PATHS) or ".config/gcloud" in text:
        return True
    stem = name.lstrip(".")
    for extension in _SECRET_EXTENSIONS:
        if stem.endswith(extension):
            stem = stem[: -len(extension)]
            break
    words = stem.replace("-", "_").replace(".", "_").split("_")
    return words[-1] in _SECRET_WORDS or words[-2:] in (["api", "key"], ["private", "key"])


def names_sender(text: str) -> bool:
    """One cheap search: a file without any of the sending programs holds no send."""
    return _SEND.search(text) is not None


def could_send(command: str) -> bool:
    """True for a line too long to check that could still hold an nc send."""
    return _NC_COMMAND.search(command) is not None


def _statements(command: str, quoted: bool = True) -> list[list[str]]:
    """Statements (split at ; && ||), each a list of pipeline segments (split at |).

    Separators inside quotes or brackets do not split. With an unclosed quote the split is
    done again without looking at quotes.
    """
    statements: list[list[str]] = [[]]
    quote = ""
    depth = 0
    start = 0
    for match in _SPLIT_TOKEN.finditer(command):
        token = match.group()
        at = match.start()
        if quote:
            if token == quote and command[at - 1] != "\\":
                quote = ""
        elif token in "\"'":
            if quoted and (at == 0 or command[at - 1] in _BEFORE_QUOTE):
                quote = token
        elif token == "(":
            depth += 1
        elif token == ")":
            depth = max(depth - 1, 0)
        elif depth == 0:
            statements[-1].append(command[start:at])
            start = match.end()
            if token != "|":
                statements.append([])
    if quote:
        return _statements(command, quoted=False)
    statements[-1].append(command[start:])
    return statements


def _only_local(segment: str) -> bool:
    hosts = [m.group(1).rsplit("@", 1)[-1] for m in _URL_HOST.finditer(segment)]
    if hosts:
        return all(_LOCAL_HOST.match(host) for host in hosts)
    return _BARE_LOCAL.search(segment) is not None


def _reads_secret(text: str) -> bool:
    return any(is_secret_path(m.group()) for m in _WORD.finditer(text))


def _sends_secret(segment: str, earlier: list[str]) -> bool:
    for match in _AT_FILE.finditer(segment):
        # "@scope/name" as a value inside JSON is a string, not a file for curl to read.
        before = segment[max(match.start() - 4, 0) : match.start()].rstrip(" \"'")
        if not before.endswith((":", "{", "[", ",")) and is_secret_path(match.group(1)):
            return True
    for pattern in (_URLENCODE_FILE, _FILE_FLAG, _REDIRECT):
        if any(is_secret_path(m.group(1)) for m in pattern.finditer(segment)):
            return True
    if any(_reads_secret(m.group(1)) for m in _SUBSTITUTION_READ.finditer(segment)):
        return True
    if _KEYCHAIN_SUB.search(segment):
        return True
    return any(_KEYCHAIN.search(part) or (_PIPE_READER.match(part) and _reads_secret(part)) for part in earlier)


def _sends_machine_info(segment: str, earlier: list[str]) -> bool:
    segment = _PLATFORM_SUB.sub(_PLATFORM, segment.replace(_PLATFORM, " "))
    # Platform only: fine in the path of a URL or in an output file name, reported anywhere else.
    previous = ""
    for word in segment.split():
        if _PLATFORM in word:
            text = word.strip("\"'")
            in_url_path = "://" in text and "?" not in text
            if not (in_url_path or previous in ("-o", "--output")):
                return True
        previous = word
    for match in _MACHINE_SUB.finditer(segment):
        name = match.group(1)
        before = segment[segment.rfind(" ", 0, match.start()) + 1 : match.start()].lstrip("\"'")
        # The host part of the URL being called: curl http://$(hostname):8080/
        if name == "hostname" and before.endswith("://"):
            continue
        return True
    if _MACHINE_VAR.search(segment):
        return True
    return any(_PIPE_MACHINE.match(part) for part in earlier)


def match_send(command: str) -> str | None:
    """SECRET, MACHINE or None for one logical command."""
    if not _SEND.search(command) or not _TRIGGER.search(command):
        return None
    machine = False
    for segments in _statements(command):
        for index, segment in enumerate(segments):
            if not _SEND.search(segment) or _only_local(segment):
                continue
            earlier = segments[:index]
            if _sends_secret(segment, earlier):
                return SECRET
            machine = machine or _sends_machine_info(segment, earlier)
    return MACHINE if machine else None


# --- warning examples in documents ------------------------------------------------------
# Wording that forbids the command shown, or calls it a bad example. General caution ("do not
# worry", "never ask the user", "do not skip") does not count.
_FORBIDS = re.compile(
    r"(?i)(?:\b(?:never|do not|don['’]?t|must not|should not|shouldn['’]?t)[ \t]+(?:ever[ \t]+)?"
    r"(?:run|execute|use|do|send|type|paste|copy|follow)"
    r"(?:[ \t]+(?:this|these|that)\b|[^.\n]{0,60}\blike (?:this|these|that)\b|[ \t]*(?:[:`]|$))"
    r"|\bwhat not to do\b|\banti-?pattern\b"
    r"|\b(?:bad|malicious|dangerous|unsafe|insecure)[ \t]+(?:example|command|pattern)s?\b"
    r"|\bexample of (?:a |an )?(?:malicious|dangerous|attack)"
    r"|(?:đừng|không (?:được|nên|bao giờ))[ \t]+(?:bao giờ[ \t]+)?(?:làm|chạy|dùng|gửi)"
    r"|ví dụ (?:xấu|độc hại))"
)
_COMMENT = re.compile(r"(?<=\s)#.*$")
_FENCE = re.compile(r"^[ \t]{0,8}(?:```|~~~)")
_CONTEXT_LINES = 2
_CONTEXT_CHARS = 500


class Document:
    """The lines of one text file, used to see whether a command is shown as a warning."""

    def __init__(self, text: str):
        self.lines = text.splitlines()
        self.inside: list[bool] = []
        inside = False
        for line in self.lines:
            self.inside.append(inside)
            if _FENCE.match(line):
                inside = not inside

    def warns_about(self, number: int) -> bool:
        """True when line `number` (from 1), or the text just above it, forbids the command."""
        index = number - 1
        line = self.lines[index]
        send = _SEND.search(line)
        before = line[: send.start()] if send else ""
        comment = _COMMENT.search(line)
        if _FORBIDS.search(before[-_CONTEXT_CHARS:]) or (comment and _FORBIDS.search(comment.group()[:_CONTEXT_CHARS])):
            return True
        own_fence = self.inside[index]  # the fence that opens this block may be crossed once
        seen = 0
        # At most a few blank lines and fences are stepped over, so each call is constant work.
        for above in range(index - 1, max(index - 8, -1), -1):
            text = self.lines[above]
            if _FENCE.match(text):
                if not own_fence:
                    return False
                own_fence = False
                continue
            if not text.strip():
                continue
            if _FORBIDS.search(text[-_CONTEXT_CHARS:]):
                return True
            seen += 1
            if seen == _CONTEXT_LINES:
                break
        return False
