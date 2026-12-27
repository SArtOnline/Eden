import pathlib
from ashare import probe as pb
codes = ["002123","002425","002291","300164","002235","300085","601212","300315","300364","301171","300785","300058","300418","603533"]
hits = []
for c in codes:
    f = pathlib.Path("data/kline") / f"{c}_qfq.csv"
    if not f.exists():
        print("miss", c); continue
    r = pb.analyze(pb.read_ohlc(f), 10, 12, 27)
    t = r.get("triggered") or []
    print(c, r.get("last_date"), "trig", [x["key"] + "@" + str(x["days_since"]) for x in t])
