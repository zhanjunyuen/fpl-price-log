# fpl-price-log

Snapshots of the public Fantasy Premier League price-progress fields
(`bootstrap-static`: price_change_percent, hourly rate, FPL's projections,
transfers in/out this gameweek, ownership) taken by GitHub Actions every 15 minutes.

- `data/global.csv` - one row per run: hours to/since deadline, total transfers this gameweek.
- `data/gw{N}/{timestamp}.csv.gz` - one row per player: every run in the 30 h before a
  deadline, the 12 h after one and just before the 00:00 UTC price change; hourly within
  72 h of a deadline, until the gameweek's last match has finished, and in short midweek
  gaps; twice a day in the quiet middle of a week-long gap.

Observed rule: a price moves at 00:00 UTC iff |price_change_percent| >= 100.
