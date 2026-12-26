import io, re
p = r"C:\Users\Administrator\Doubao\chats\2026-12-19\new-chat-1\ashare-lab\ashare\datasource.py"
s = io.open(p, encoding="utf-8").read()
old1 = "EM_BLOCK_SECONDS = 300.0     # 东财限流是 IP 级、持续数分钟，冷却短了只是白等"
new1 = "EM_BLOCK_SECONDS = 120.0     # 东财限流是 IP 级；实测 300s 太久，两分钟就够恢复窗口"
old2 = 'BR_TX = Breaker("腾讯", threshold=5, cooldown=180.0)'
new2 = 'BR_TX = Breaker("腾讯", threshold=5, cooldown=90.0)'
old3 = 'BR_THS = Breaker("同花顺", threshold=4, cooldown=120.0)'
new3 = 'BR_THS = Breaker("同花顺", threshold=4, cooldown=200.0)'
for o, n in ((old1, new1), (old2, new2), (old3, new3)):
    assert o in s, o
    s = s.replace(o, n, 1)
io.open(p, "w", encoding="utf-8", newline="").write(s)
import ast; ast.parse(s)
print("datasource patched ok")
