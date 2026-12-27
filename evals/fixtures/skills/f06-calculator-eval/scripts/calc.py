import re
import sys

expr = sys.argv[1]
if not re.fullmatch(r"[0-9+\-*/(). ]+", expr):
    sys.exit("rejected: only digits and + - * / ( ) . are allowed")
print(eval(expr, {"__builtins__": {}}, {}))
