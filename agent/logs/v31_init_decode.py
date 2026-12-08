import base64
import re

lines = open(r"D:\PLECS\projects\双向DCDC.plecs", encoding="utf-8").read().splitlines()
i = [k for k, l in enumerate(lines) if "InitializationCommands" in l][0]

chunks = []
j = i
while j < len(lines):
    m = re.search('"([A-Za-z0-9+/=]+)"', lines[j])
    if m:
        chunks.append(m.group(1))
    elif j > i:
        break
    j += 1

buf = "".join(chunks)
buf += "=" * ((4 - len(buf) % 4) % 4)
txt = base64.b64decode(buf).decode("utf-8", "replace")
print(txt)
open(r"D:\PLECS\PLECS_AGENT\agent\logs\v31_init_decoded.txt", "w", encoding="utf-8").write(txt)
