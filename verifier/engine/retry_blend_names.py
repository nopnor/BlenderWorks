"""Prepare a temporary read copy for Blender 5.1's numeric name overflow."""
import gzip
import json
from pathlib import Path
import re
import sys

source, target = map(Path, sys.argv[1:3])
raw = source.read_bytes()
if raw.startswith(b'BLENDER'):
    data = raw
elif raw[:4] == b'\x28\xb5\x2f\xfd':
    import zstandard
    with source.open('rb') as compressed:
        data = zstandard.ZstdDecompressor().stream_reader(compressed).read()
elif raw[:2] == b'\x1f\x8b':
    data = gzip.decompress(raw)
else:
    raise ValueError('未知的 .blend 压缩格式')

if not data.startswith(b'BLENDER'):
    raise ValueError('解压后不是 Blender 工程')
names = []
def fix(match):
    names.append(match.group().decode('latin1'))
    return match[1] + b'_' + match[2]
# Match any 2-letter uppercase Blender datablock prefix (OB, ME, MA, GR, CU, etc., incl. UTF-8 chars) with >=9 digit numeric suffix
data = re.sub(rb'([A-Z]{2}[^\x00]{1,240}?)\.([0-9]{9,})(?=\x00)', fix, data)
if not names:
    raise ValueError('未找到超长小数对象名')
target.write_bytes(data)
print(json.dumps({'changed_name_separators': len(names)}))
