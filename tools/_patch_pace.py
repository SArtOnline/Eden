import io
p = r"C:\Users\Administrator\Doubao\chats\2026-12-19\new-chat-1\ashare-lab\app.py"
s = io.open(p, encoding="utf-8").read()
subs = [
 ('pace = {"rate": 4.5, "next": time.time(),',
  'pace = {"rate": 3.5, "next": time.time(),'),
 ('                    if pace["ok_streak"] >= 60 and pace["rate"] < 8.0:\n'
  '                        pace["rate"] = min(8.0, pace["rate"] + 0.5)',
  '                    if pace["ok_streak"] >= 80 and pace["rate"] < 6.0:\n'
  '                        pace["rate"] = min(6.0, pace["rate"] + 0.3)'),
 ('            return any((stt.get(k) or {}).get("available", True) for k in ("em", "tx", "ths"))',
  '            # 同花顺本机已 403，不再当"救命源"，否则会假活着反复撞墙\n'
  '            return any((stt.get(k) or {}).get("available", True) for k in ("em", "tx"))'),
]
for o, n in subs:
    assert o in s, o[:40]
    s = s.replace(o, n, 1)
io.open(p, "w", encoding="utf-8", newline="").write(s)
import ast; ast.parse(s)
print("app patched ok")
