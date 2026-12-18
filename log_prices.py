#!/usr/bin/env python3
"""FPL price-progress logger (every 15 min; full player snapshot when it matters) (to learn the transfer rush around deadlines).

FPL publishes per player (2026-27): price_change_percent (progress to a rise/fall,
+-100 triggers), price_change_hourly_rate (net transfers/hour now), and
price_change_projections (FPL's CONSTANT-rate projection for the next 3 nightly
changes at 00:00 UTC). FPL assumes a flat rate; real transfers bunch up before
the deadline (and after a gameweek finishes). This logs one snapshot an hour so
the shape of that rush can be measured and used to forecast which night a
player crosses 100%.

Self-contained (stdlib only, no project imports) because it runs from launchd
out of ~/Library/Application Support/fpl-price-log/ — macOS blocks background
jobs from reading ~/Desktop. Source of truth: tools/log_prices.py in the repo;
install/refresh with tools/install_price_logger.sh.

Schedule (:05/:20/:35/:50): global.csv every run; the per-player snapshot every
run in the dense windows - the last 30 h before a deadline (the rush), the first
12 h after one, and the run before each 00:00 UTC price change (last state before
the change); hourly within 72 h of a deadline, until the gameweek's last match
has finished, and in short midweek gaps; twice a day in the quiet middle of a
week-long gap (gameweek finished and the next deadline > 72 h away).
Price rule seen in the log: a price moves at 00:00 UTC iff |pct| >= 100.

Runs in two places: this Mac (launchd, tools/install_price_logger.sh) and GitHub
Actions (repo fpl-price-log, FPL_PRICE_LOG_SNAPSHOTS=1, works with the Mac off).
tools/price_trends.py merges both, preferring the GitHub rows.

Writes, under OUT_DIR (default: the folder this script lives in, /data):
  global.csv            ts, next_gw, deadline, h_to_deadline, h_since_deadline,
                        total_in_event, total_out_event, total_players
  gw{N}.csv             one row per player per hour for the gameweek N being
                        transferred into: ts, id, cost, pct, rate, in_ev, out_ev,
                        sel, locked, proj0, proj1, proj2
  flags.csv             every run, players whose flag changed: ts, id, status,
                        chance, news_added, news (first run = everyone)
"""
import csv, datetime, json, os, sys, urllib.request

API = "https://fantasy.premierleague.com/api/bootstrap-static/"
OUT_DIR = os.environ.get("FPL_PRICE_LOG_DIR") or os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")
SNAPSHOTS = os.environ.get("FPL_PRICE_LOG_SNAPSHOTS") == "1"   # GitHub Actions copy (repo fpl-price-log)


def fetch(tries=6, wait=20):
    """Retry: a run fired just after the Mac wakes often hits DNS before the network
    is back (that is what left the gaps on 10 Dec), so wait and try again."""
    import time
    req = urllib.request.Request(API, headers={"User-Agent": "Mozilla/5.0 (price-progress logger)"})
    for k in range(tries):
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                return json.load(r)
        except Exception:
            if k == tries - 1:
                raise
            time.sleep(wait)


def iso(s):
    return datetime.datetime.fromisoformat(s.replace("Z", "+00:00"))


def append(path, header, rows):
    new = not os.path.exists(path)
    with open(path, "a", newline="") as fh:
        w = csv.writer(fh)
        if new:
            w.writerow(header)
        w.writerows(rows)


def log_flags(els, ts):
    """flags.csv: one row per player whose availability flag (status, chance next round)
    changed since the last run, every run (15 min). FPL rescales a player's price
    progress when his flag changes (doubtful x0.54, injured x0.36, cleared back to x1;
    seen 18 Dec 15:00), so the change times are needed to measure it. The first run
    writes everyone as the baseline. State in flags_last.json."""
    state_p = os.path.join(OUT_DIR, "flags_last.json")
    try:
        last = json.load(open(state_p))
    except Exception:
        last = {}
    cur, rows = {}, []
    for e in els:
        st = [e.get("status") or "", e.get("chance_of_playing_next_round")]
        cur[str(e["id"])] = st
        if last.get(str(e["id"])) != st:
            rows.append([ts, e["id"], st[0], "" if st[1] is None else st[1], e.get("news_added") or "",
                         (e.get("news") or "")[:80]])
    if rows:
        append(os.path.join(OUT_DIR, "flags.csv"), ["ts", "id", "status", "chance", "news_added", "news"], rows)
    with open(state_p, "w") as fh:
        json.dump(cur, fh)


def main():
    os.makedirs(OUT_DIR, exist_ok=True)
    b = fetch()
    now = datetime.datetime.now(datetime.timezone.utc)
    ts = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    events = b["events"]
    nxt = next((e for e in events if e.get("is_next")), None)
    if nxt is None:
        print(f"{ts} no next gameweek (season over?) - nothing logged")
        return 0
    dl = iso(nxt["deadline_time"])
    past = [iso(e["deadline_time"]) for e in events if iso(e["deadline_time"]) <= now]
    since = (now - max(past)).total_seconds() / 3600 if past else ""
    els = b["elements"]
    tin = sum(int(e.get("transfers_in_event") or 0) for e in els)
    tout = sum(int(e.get("transfers_out_event") or 0) for e in els)
    append(os.path.join(OUT_DIR, "global.csv"),
           ["ts", "next_gw", "deadline", "h_to_deadline", "h_since_deadline",
            "total_in_event", "total_out_event", "total_players"],
           [[ts, nxt["id"], nxt["deadline_time"], round((dl - now).total_seconds() / 3600, 2),
             round(since, 2) if since != "" else "", tin, tout, b.get("total_players")]])
    log_flags(els, ts)
    h_to = (dl - now).total_seconds() / 3600
    gap = (dl - max(past)).total_seconds() / 3600 if past else 0     # hours between the two deadlines
    dense = (h_to <= 30) or (since != "" and since <= 12) or (now.hour == 23 and now.minute >= 45)
    # Otherwise snapshot by the age of the last one (robust to late runs - GitHub's
    # scheduler can be 5-15 min late, so no fixed-minute test): hourly in the 72 h
    # before a deadline, while the current gameweek's matches are still on, and in
    # short (midweek) gaps; twice a day in the quiet middle of a week-long gap (user,
    # 2026-12-11: Tue-Thu see little activity) - pre-midnight run plus one ~11 h later.
    # ...and only once the gameweek just started has FINISHED: after a Fri/Sat
    # deadline transfers stay active until its last match (usually Monday) - user.
    cur = next((e for e in events if e.get("is_current")), None)
    gw_live = bool(cur) and not cur.get("finished")
    quiet = gap >= 144 and h_to > 72 and not gw_live
    min_age = 11 * 3600 if quiet else 50 * 60
    marker = os.path.join(OUT_DIR, "last_snapshot.txt")
    try:
        last = iso(open(marker).read().strip())
    except Exception:
        last = None
    if not dense and last is not None and (now - last).total_seconds() < min_age:
        print(f"{ts} global only ({round(h_to, 1)}h to deadline{', quiet' if quiet else ''})")
        return 0
    rows = []
    for e in els:
        pr = {p.get("offset"): p.get("projected_percent") for p in (e.get("price_change_projections") or [])}
        rows.append([ts, e["id"], e["now_cost"], e.get("price_change_percent"), e.get("price_change_hourly_rate"),
                     e.get("transfers_in_event"), e.get("transfers_out_event"), e.get("selected_by_percent"),
                     e.get("price_change_locked_until") or "", pr.get(0, ""), pr.get(1, ""), pr.get(2, "")])
    header = ["ts", "id", "cost", "pct", "rate", "in_ev", "out_ev", "sel", "locked", "proj0", "proj1", "proj2"]
    import gzip, shutil
    with open(marker, "w") as fh:
        fh.write(ts)
    if SNAPSHOTS:
        # Remote (git) mode: one small gzipped file per snapshot, so each commit adds
        # ~15 KB instead of rewriting a multi-MB csv.
        d = os.path.join(OUT_DIR, f"gw{nxt['id']}")
        os.makedirs(d, exist_ok=True)
        with gzip.open(os.path.join(d, now.strftime("%Y%m%dT%H%MZ") + ".csv.gz"), "wt", newline="") as fh:
            w = csv.writer(fh); w.writerow(header); w.writerows(rows)
        print(f"{ts} snapshot GW{nxt['id']}: {len(rows)} players, {round(h_to, 1)}h to deadline, {tin:,} transfers in so far")
        return 0
    append(os.path.join(OUT_DIR, f"gw{nxt['id']}.csv"), header, rows)
    # Finished gameweeks' files are only read for analysis: gzip them (~8x smaller).
    for name in os.listdir(OUT_DIR):
        if name.startswith("gw") and name.endswith(".csv") and name[2:-4].isdigit() and int(name[2:-4]) < nxt["id"]:
            src = os.path.join(OUT_DIR, name)
            with open(src, "rb") as fi, gzip.open(src + ".gz", "wb") as fo:
                shutil.copyfileobj(fi, fo)
            os.remove(src)
    print(f"{ts} logged GW{nxt['id']}: {len(rows)} players, {round((dl - now).total_seconds() / 3600, 1)}h to deadline, "
          f"{tin:,} transfers in so far")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:  # never let launchd spin on a crash; it just retries next hour
        print(f"{datetime.datetime.now(datetime.timezone.utc).isoformat()} ERROR {exc!r}", file=sys.stderr)
        sys.exit(0)
