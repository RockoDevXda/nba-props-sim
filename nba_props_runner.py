import datetime
import json
import math
import os
import re
from collections import defaultdict
from zoneinfo import ZoneInfo
import requests

try:
    from bs4 import BeautifulSoup
except Exception:
    BeautifulSoup = None

ODDS_API_KEY = os.getenv("ODDS_API_KEY", "").strip()

ESPN_SCOREBOARD_URL = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba/scoreboard"
ESPN_SUMMARY_URL = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba/summary"
ESPN_TEAMS_URL = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba/teams"
ESPN_TEAM_DETAIL_URL = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba/teams/{team_id}"
ESPN_ROSTER_URL = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba/teams/{team_id}/roster"
ESPN_GAMELOG_URL = "https://site.web.api.espn.com/apis/common/v3/sports/basketball/nba/athletes/{athlete_id}/gamelog"
PRIZEPICKS_PROJECTIONS_URL = "https://api.prizepicks.com/projections"
BBR_RATINGS_URL = "https://www.basketball-reference.com/leagues/NBA_2027_ratings.html"
ODDS_GAMES_URL = "https://api.the-odds-api.com/v4/sports/basketball_nba/odds"
HISTORY_FILE = "recap_history.json"

PRIZEPICKS_STAT_MAP = {
    "points": ("PTS", "Pts"),
    "rebounds": ("REB", "Reb"),
    "assists": ("AST", "Ast"),
    "3-pt made": ("3PM", "3PM"),
    "3-pointers made": ("3PM", "3PM"),
    "pts+rebs+asts": ("PRA", "PRA"),
}

BOOK_TITLE_ALIASES = {
    "draftkings": "DraftKings",
    "fanduel": "FanDuel",
    "betmgm": "BetMGM",
    "caesars": "Caesars",
    "espnbet": "ESPN BET",
    "pinnacle": "Pinnacle",
    "prizepicks": "PrizePicks",
    "underdog": "Underdog",
    "hardrockbet": "Hard Rock Bet",
}

NBA_TEAM_ALIASES = {
    "ATL": ["atlanta hawks", "hawks"],
    "BOS": ["boston celtics", "celtics"],
    "BKN": ["brooklyn nets", "nets"],
    "CHA": ["charlotte hornets", "hornets"],
    "CHI": ["chicago bulls", "bulls"],
    "CLE": ["cleveland cavaliers", "cavaliers", "cavs"],
    "DAL": ["dallas mavericks", "mavericks", "mavs"],
    "DEN": ["denver nuggets", "nuggets"],
    "DET": ["detroit pistons", "pistons"],
    "GS": ["golden state warriors", "warriors", "gsw"],
    "GSW": ["golden state warriors", "warriors", "gsw"],
    "HOU": ["houston rockets", "rockets"],
    "IND": ["indiana pacers", "pacers"],
    "LAC": ["los angeles clippers", "la clippers", "clippers"],
    "LAL": ["los angeles lakers", "la lakers", "lakers"],
    "MEM": ["memphis grizzlies", "grizzlies"],
    "MIA": ["miami heat", "heat"],
    "MIL": ["milwaukee bucks", "bucks"],
    "MIN": ["minnesota timberwolves", "timberwolves", "wolves"],
    "NO": ["new orleans pelicans", "pelicans", "nop"],
    "NOP": ["new orleans pelicans", "pelicans", "nop"],
    "NY": ["new york knicks", "knicks", "nyk"],
    "NYK": ["new york knicks", "knicks", "nyk"],
    "OKC": ["oklahoma city thunder", "thunder"],
    "ORL": ["orlando magic", "magic"],
    "PHI": ["philadelphia 76ers", "76ers", "sixers"],
    "PHX": ["phoenix suns", "suns"],
    "POR": ["portland trail blazers", "trail blazers", "blazers"],
    "SAC": ["sacramento kings", "kings"],
    "SA": ["san antonio spurs", "spurs", "sas"],
    "SAS": ["san antonio spurs", "spurs", "sas"],
    "TOR": ["toronto raptors", "raptors"],
    "UTAH": ["utah jazz", "jazz"],
    "UTA": ["utah jazz", "jazz"],
    "WAS": ["washington wizards", "wizards", "wsh"],
    "WSH": ["washington wizards", "wizards", "wsh"],
}

BROWSER_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36",
    "Accept": "application/json, text/plain, */*",
    "Referer": "https://app.prizepicks.com/",
}


def normalize_name(name: str) -> str:
    s = (name or "").lower().replace(".", "").replace("'", "").replace("-", " ")
    s = re.sub(r"[^a-z0-9\s]", "", s)
    s = re.sub(r"\b(jr|sr|ii|iii|iv|v)\b", "", s)
    return re.sub(r"\s+", " ", s).strip()


def _parse_stat_num(raw_val) -> float:
    if raw_val is None:
        return 0.0
    s = str(raw_val).strip()
    if not s or s in ("--", "-"):
        return 0.0
    if ":" in s:
        parts = s.split(":")
        try:
            mins = float(parts[0])
            secs = float(parts[1]) / 60.0 if len(parts) > 1 else 0.0
            return mins + secs
        except ValueError:
            return 0.0
    head = s.split("-")[0].strip()
    try:
        return float(head)
    except ValueError:
        return 0.0


def format_book_name(key: str, title: str = "") -> str:
    k = (key or "").lower().strip()
    if k in BOOK_TITLE_ALIASES:
        return BOOK_TITLE_ALIASES[k]
    return (title or "").strip() or k.upper()


def fmt_american(am: float) -> str:
    n = int(round(float(am)))
    return f"+{n}" if n > 0 else f"{n}"


def american_to_implied(am: float) -> float:
    am = float(am)
    if am == 0:
        return 0.5
    return (100.0 / (am + 100.0)) if am > 0 else (abs(am) / (abs(am) + 100.0))


def american_to_decimal(am: float) -> float:
    am = float(am)
    if am == 0 or (-100 < am < 100):
        return 1.909
    return (1.0 + am / 100.0) if am > 0 else (1.0 + 100.0 / abs(am))


def implied_to_american(prob: float) -> int:
    p = max(0.01, min(0.99, float(prob)))
    return int(round(-100.0 * p / (1.0 - p))) if p >= 0.5 else int(round(100.0 * (1.0 - p) / p))


def calc_ev_pct(model_prob_pct: float, american_odds: float) -> float:
    p = max(0.0, min(1.0, float(model_prob_pct) / 100.0))
    q = 1.0 - p
    b = max(0.01, american_to_decimal(american_odds) - 1.0)
    return round(((p * b) - q) * 100.0, 1)


def normal_cdf(x: float, mean: float, std: float) -> float:
    sigma = max(0.75, float(std))
    z = (float(x) - float(mean)) / (sigma * math.sqrt(2.0))
    return 0.5 * (1.0 + math.erf(z))


def calc_side_prob_pct(proj_mean: float, line_val: float, side: str, std_val: float) -> float:
    p_under = normal_cdf(line_val, proj_mean, std_val)
    p_over = 1.0 - p_under
    raw = p_under if side == "U" else p_over
    return round(max(5.0, min(95.0, raw * 100.0)), 1)


def compute_no_vig_and_best(book_offers: list[dict], model_prob_pct: float) -> dict:
    if not book_offers:
        return {
            "best_book": "PrizePicks (-110)",
            "best_odds": -110,
            "no_vig_odds": -110,
            "no_vig_prob": 50.0,
            "market_ev_pct": calc_ev_pct(model_prob_pct, -110),
        }

    best_entry = max(
        book_offers,
        key=lambda x: american_to_decimal(x["price"]),
    )
    best_odds = int(best_entry["price"])
    best_book = best_entry["book"]

    fair_probs = []
    for offer in book_offers:
        p_side = american_to_implied(offer["price"])
        opp_odds = offer.get("opp_price")
        if opp_odds is not None:
            p_opp = american_to_implied(opp_odds)
            total_imp = p_side + p_opp
            if total_imp > 0:
                fair_probs.append(p_side / total_imp)
        else:
            fair_probs.append(p_side)

    no_vig_p = (sum(fair_probs) / len(fair_probs)) if fair_probs else 0.5
    return {
        "best_book": best_book,
        "best_odds": best_odds,
        "no_vig_odds": implied_to_american(no_vig_p),
        "no_vig_prob": round(no_vig_p * 100.0, 1),
        "market_ev_pct": calc_ev_pct(model_prob_pct, best_odds),
    }


def fetch_bbr_team_ratings() -> dict[str, dict]:
    """Fetches 2026-27 NBA team net rating signals from Basketball-Reference safely."""
    out = {}
    if BeautifulSoup is None:
        return out
    try:
        resp = requests.get(
            BBR_RATINGS_URL,
            headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"},
            timeout=12,
        )
        print(f"BBR ratings HTTP status: {resp.status_code}")
        if not resp.ok:
            return out
        soup = BeautifulSoup(resp.text, "html.parser")
        table = soup.find("table", id="ratings") or soup.find("table")
        if not table:
            return out

        matched_teams = 0
        for tr in table.find_all("tr"):
            cells = [td.get_text(" ", strip=True) for td in tr.find_all(["td", "th"])]
            if len(cells) < 10:
                continue
            row_lower = " ".join(cells[:4]).lower()
            matched_abbrs = []
            for abbr, terms in NBA_TEAM_ALIASES.items():
                if any(t in row_lower for t in terms):
                    matched_abbrs.append(abbr)
            if not matched_abbrs:
                continue

            nums = []
            for c in cells[7:]:
                m = re.match(r"^[-+]?\d+(?:\.\d+)?$", c.strip())
                if m:
                    val = float(c.strip())
                    if -20.0 <= val <= 20.0:
                        nums.append(val)
            if nums:
                net_rtg = max(-12.0, min(12.0, nums[-1]))
                nudge = round((net_rtg / 12.0) * 1.5, 2)
                entry = {"nudge": nudge, "nrtg": round(net_rtg, 1)}
                for ab in matched_abbrs:
                    out[ab] = entry
                matched_teams += 1

        print(f"BBR integrated {matched_teams} team rating signals.")
    except Exception as e:
        print(f"BBR ratings fallback warning: {e}")
    return out


def build_bbr_rating_note(home_abbr: str, h_nudge: float, away_abbr: str, a_nudge: float) -> str:
    """Formats BBR nudges for both teams when active (>= 0.15 pts), ordering home then away."""
    parts = []
    if abs(h_nudge) >= 0.15:
        parts.append(f"{home_abbr} {h_nudge:+.1f}")
    if abs(a_nudge) >= 0.15:
        parts.append(f"{away_abbr} {a_nudge:+.1f}")
    return f"BBR: {' | '.join(parts)}" if parts else ""


def load_existing_json_list(path: str) -> list[dict]:
    if not os.path.exists(path):
        return []
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, list) else []
    except Exception:
        return []


def fetch_espn_scoreboard(date_yyyymmdd: str) -> list[dict]:
    try:
        resp = requests.get(ESPN_SCOREBOARD_URL, params={"dates": date_yyyymmdd, "limit": 100}, timeout=15)
        if resp.ok:
            return resp.json().get("events") or []
    except Exception as e:
        print(f"ESPN scoreboard error ({date_yyyymmdd}): {e}")
    return []


def fetch_espn_summary(event_id: str) -> dict:
    if not event_id:
        return {}
    try:
        resp = requests.get(ESPN_SUMMARY_URL, params={"event": event_id}, timeout=12)
        if resp.ok:
            data = resp.json()
            return data if isinstance(data, dict) else {}
    except Exception:
        pass
    return {}


def fetch_slate_events(us_now: datetime.datetime) -> list[dict]:
    today_str = us_now.strftime("%Y%m%d")
    tomorrow_str = (us_now + datetime.timedelta(days=1)).strftime("%Y%m%d")

    today_evs = fetch_espn_scoreboard(today_str)
    print(f"ESPN scoreboard {today_str}: {len(today_evs)} events")

    any_started_today = bool(today_evs) and any(
        (ev.get("status") or {}).get("type", {}).get("state") in ("in", "post")
        for ev in today_evs
    )

    seen_ids = set()
    merged = []

    if not today_evs or any_started_today:
        tomorrow_evs = fetch_espn_scoreboard(tomorrow_str)
        print(f"ESPN scoreboard {tomorrow_str}: {len(tomorrow_evs)} events")
        for ev in tomorrow_evs:
            eid = str(ev.get("id", ""))
            if eid and eid not in seen_ids:
                seen_ids.add(eid)
                merged.append(ev)

    for ev in today_evs:
        eid = str(ev.get("id", ""))
        if eid and eid not in seen_ids:
            seen_ids.add(eid)
            merged.append(ev)

    return merged


def fetch_team_ratings_map() -> dict[str, dict]:
    ratings = {}
    try:
        resp = requests.get(ESPN_TEAMS_URL, timeout=15)
        if not resp.ok:
            return ratings
        teams = (
            ((resp.json().get("sports") or [{}])[0].get("leagues") or [{}])[0].get("teams")
            or []
        )
        for entry in teams:
            t = entry.get("team") or {}
            tid = str(t.get("id") or "")
            if not tid:
                continue
            ppg = 114.0
            oppg = 114.0
            try:
                d_resp = requests.get(ESPN_TEAM_DETAIL_URL.format(team_id=tid), timeout=10)
                if d_resp.ok:
                    tdata = d_resp.json().get("team") or {}
                    for cat in ((tdata.get("record") or {}).get("items") or []):
                        for st in (cat.get("stats") or []):
                            nm = (st.get("name") or "").lower()
                            val = float(st.get("value") or 0)
                            if nm in ("avgpointsfor", "pointsfor") and 0 < val <= 150:
                                ppg = val
                            elif nm in ("avgpointsagainst", "pointsagainst") and 0 < val <= 150:
                                oppg = val
            except Exception:
                pass
            pace = round(96.0 + ((ppg + oppg - 228.0) * 0.18), 1)
            ratings[tid] = {
                "ppg": round(ppg, 1),
                "oppg": round(oppg, 1),
                "pace": max(92.0, min(106.0, pace)),
            }
    except Exception as e:
        print(f"ESPN team ratings error: {e}")
    return ratings


def fetch_team_roster(team_id: str, team_abbr: str) -> dict[str, dict]:
    players = {}
    if not team_id:
        return players
    try:
        resp = requests.get(ESPN_ROSTER_URL.format(team_id=team_id), timeout=15)
        if not resp.ok:
            return players
        athletes = resp.json().get("athletes") or []
        for item in athletes:
            group = item.get("items") if isinstance(item, dict) and "items" in item else [item]
            for ath in group:
                if not isinstance(ath, dict):
                    continue
                injuries = ath.get("injuries") or []
                out_flag = any(
                    str((inj.get("status") or "")).lower() in ("out", "doubtful", "suspended")
                    for inj in injuries
                    if isinstance(inj, dict)
                )
                if out_flag:
                    continue
                full_name = ath.get("displayName") or ath.get("fullName") or ""
                if not full_name:
                    continue
                norm = normalize_name(full_name)
                players[norm] = {
                    "id": str(ath.get("id") or norm),
                    "player": full_name,
                    "team": team_abbr,
                }
    except Exception as e:
        print(f"Roster fetch error ({team_abbr}): {e}")
    return players


def fetch_player_last10_logs(athlete_id: str) -> dict:
    empty = {"games": 0, "avg_min": 0.0, "stats": {"PTS": [], "REB": [], "AST": [], "3PM": [], "PRA": []}}
    if not athlete_id or not str(athlete_id).isdigit():
        return empty
    try:
        resp = requests.get(ESPN_GAMELOG_URL.format(athlete_id=athlete_id), timeout=12)
        if not resp.ok:
            return empty
        data = resp.json()
        raw_labels = data.get("labels") or []
        raw_names = data.get("names") or []
        labels = [str(x).upper().strip() for x in raw_labels]
        names = [str(x).lower().strip() for x in raw_names]

        def idx_of(label_cands, name_cands):
            for c in label_cands:
                if c in labels:
                    return labels.index(c)
            for c in name_cands:
                if c in names:
                    return names.index(c)
            return -1

        i_min = idx_of(["MIN"], ["minutes"])
        i_pts = idx_of(["PTS"], ["points"])
        i_reb = idx_of(["REB"], ["rebounds", "totalrebounds"])
        i_ast = idx_of(["AST"], ["assists"])
        i_3pm = idx_of(
            ["3PM", "3PT"],
            ["threepointfieldgoalsmade-threepointfieldgoalsattempted", "threepointfieldgoalsmade"],
        )

        raw_events = []
        for season_grp in (data.get("seasonTypes") or []):
            for cat in (season_grp.get("categories") or []):
                for ev_row in (cat.get("events") or []):
                    st_list = ev_row.get("stats") or []
                    if st_list:
                        raw_events.append(st_list)

        if not raw_events:
            for ev_row in (data.get("events") or []):
                st_list = ev_row.get("stats") or []
                if st_list:
                    raw_events.append(st_list)

        last10 = raw_events[:10]
        if not last10:
            return empty

        mins, pts_l, reb_l, ast_l, tpm_l, pra_l = [], [], [], [], [], []
        for s in last10:
            m_val = _parse_stat_num(s[i_min]) if 0 <= i_min < len(s) else 0.0
            if m_val <= 0:
                continue
            p_val = _parse_stat_num(s[i_pts]) if 0 <= i_pts < len(s) else 0.0
            r_val = _parse_stat_num(s[i_reb]) if 0 <= i_reb < len(s) else 0.0
            a_val = _parse_stat_num(s[i_ast]) if 0 <= i_ast < len(s) else 0.0
            t_val = _parse_stat_num(s[i_3pm]) if 0 <= i_3pm < len(s) else 0.0

            mins.append(m_val)
            pts_l.append(p_val)
            reb_l.append(r_val)
            ast_l.append(a_val)
            tpm_l.append(t_val)
            pra_l.append(round(p_val + r_val + a_val, 1))

        if not mins:
            return empty

        return {
            "games": len(mins),
            "avg_min": round(sum(mins) / len(mins), 1),
            "stats": {
                "PTS": pts_l,
                "REB": reb_l,
                "AST": ast_l,
                "3PM": tpm_l,
                "PRA": pra_l,
            },
        }
    except Exception:
        return empty


def mean_and_std(vals: list[float]) -> tuple[float, float]:
    if not vals:
        return 0.0, 2.5
    m = sum(vals) / len(vals)
    if len(vals) < 2:
        return round(m, 1), max(1.5, round(m * 0.25, 1))
    var = sum((x - m) ** 2 for x in vals) / (len(vals) - 1)
    sd = max(1.0, math.sqrt(var))
    return round(m, 1), round(sd, 1)


def build_streak_info(vals: list[float], line_val: float, side: str) -> tuple[str, str, int]:
    if not vals:
        return "", "", 0
    ordered = list(reversed(vals))
    flags = []
    hits = 0
    for v in ordered:
        ok = (v < line_val) if side == "U" else (v > line_val)
        if ok:
            hits += 1
            flags.append("1")
        else:
            flags.append("0")
    return "".join(flags), f"{hits}/{len(flags)}", hits


def fetch_prizepicks_nba_props() -> dict[tuple[str, str, float], dict]:
    """Fetches live NBA player prop lines from PrizePicks public projections feed (free, no API key)."""
    grouped = defaultdict(dict)
    try:
        resp = requests.get(
            PRIZEPICKS_PROJECTIONS_URL,
            params={"league_id": 7, "per_page": 250, "single_stat": "true"},
            headers=BROWSER_HEADERS,
            timeout=15,
        )
        print(f"PrizePicks NBA projections status: {resp.status_code}")
        if not resp.ok:
            print(f"PrizePicks response preview: {resp.text[:200]}")
            return grouped
        payload = resp.json() if resp.text else {}
        if not isinstance(payload, dict):
            return grouped

        players_by_id = {}
        for item in (payload.get("included") or []):
            if not isinstance(item, dict):
                continue
            if item.get("type") == "new_player":
                attrs = item.get("attributes") or {}
                pname = str(attrs.get("display_name") or attrs.get("name") or "").strip()
                if pname:
                    players_by_id[str(item.get("id"))] = pname

        count = 0
        for proj in (payload.get("data") or []):
            if not isinstance(proj, dict):
                continue
            attrs = proj.get("attributes") or {}
            if str(attrs.get("odds_type") or "standard").lower() != "standard":
                continue
            stat_key = str(attrs.get("stat_type") or "").lower().strip()
            mapped = PRIZEPICKS_STAT_MAP.get(stat_key)
            if not mapped:
                continue
            stat_code, _ = mapped
            line_raw = attrs.get("line_score")
            if line_raw is None:
                continue
            line_val = float(line_raw)
            if line_val <= 0:
                continue

            rel_player = (((proj.get("relationships") or {}).get("new_player") or {}).get("data") or {})
            pid = str(rel_player.get("id") or "")
            raw_name = players_by_id.get(pid) or str(attrs.get("description") or "")
            p_norm = normalize_name(raw_name)
            if not p_norm:
                continue

            grouped[(p_norm, stat_code, line_val)]["PrizePicks"] = {
                "book": "PrizePicks",
                "over_odds": -110,
                "under_odds": -110,
            }
            count += 1

        print(f"PrizePicks parsed {count} NBA standard prop lines.")
    except Exception as e:
        print(f"PrizePicks NBA fetch error: {e}")
    return grouped


def fetch_odds_api_games() -> list[dict]:
    if not ODDS_API_KEY:
        print("ODDS_API_KEY not set; using ESPN game lines.")
        return []
    try:
        resp = requests.get(
            ODDS_GAMES_URL,
            params={
                "apiKey": ODDS_API_KEY,
                "regions": "us,eu",
                "markets": "h2h,spreads,totals",
                "oddsFormat": "american",
            },
            timeout=15,
        )
        print(f"Odds API games status: {resp.status_code}")
        if not resp.ok:
            print(f"Odds API games skipped ({resp.status_code}); falling back to ESPN odds.")
            return []
        data = resp.json()
        return data if isinstance(data, list) else []
    except Exception as e:
        print(f"Odds API games error: {e}")
        return []


def match_odds_event(home_team: str, away_team: str, odds_games: list[dict]) -> dict | None:
    h_norm = normalize_name(home_team)
    a_norm = normalize_name(away_team)
    h_words = [w for w in h_norm.split() if len(w) >= 3]
    a_words = [w for w in a_norm.split() if len(w) >= 3]
    for ev in odds_games:
        oh = normalize_name(ev.get("home_team", ""))
        oa = normalize_name(ev.get("away_team", ""))
        if ((h_norm in oh or oh in h_norm) or any(w in oh for w in h_words)) and (
            (a_norm in oa or oa in a_norm) or any(w in oa for w in a_words)
        ):
            return ev
    return None


def extract_espn_fallback_markets(comp: dict) -> dict:
    spread_pts = None
    total_pts = None
    home_sp_offers = []
    away_sp_offers = []
    over_offers = []
    under_offers = []

    odds_list = comp.get("odds") or []
    odds_info = odds_list[0] if isinstance(odds_list, list) and odds_list and isinstance(odds_list[0], dict) else {}
    if odds_info:
        raw_sp = odds_info.get("spread")
        if raw_sp is not None and str(raw_sp).strip() not in ("", "0", "0.0"):
            spread_pts = float(raw_sp)
            home_sp_offers.append({"book": "ESPN", "price": -110, "opp_price": -110})
            away_sp_offers.append({"book": "ESPN", "price": -110, "opp_price": -110})
        raw_ou = odds_info.get("overUnder")
        if raw_ou is not None and float(raw_ou) > 150.0:
            total_pts = float(raw_ou)
            over_offers.append({"book": "ESPN", "price": -110, "opp_price": -110})
            under_offers.append({"book": "ESPN", "price": -110, "opp_price": -110})

    return {
        "spread_pts": spread_pts,
        "total_pts": total_pts,
        "home_sp_offers": home_sp_offers,
        "away_sp_offers": away_sp_offers,
        "over_offers": over_offers,
        "under_offers": under_offers,
    }


def extract_real_game_markets(odds_event: dict | None, espn_comp: dict) -> dict:
    spread_pts = None
    total_pts = None
    home_sp_offers = []
    away_sp_offers = []
    over_offers = []
    under_offers = []

    if odds_event:
        oh_name = odds_event.get("home_team", "")
        oa_name = odds_event.get("away_team", "")
        for bm in (odds_event.get("bookmakers") or []):
            book_label = format_book_name(bm.get("key", ""), bm.get("title", ""))
            for mkt in (bm.get("markets") or []):
                mk = mkt.get("key")
                outs = mkt.get("outcomes") or []
                if mk == "spreads":
                    h_out = next((o for o in outs if o.get("name") == oh_name), None)
                    a_out = next((o for o in outs if o.get("name") == oa_name), None)
                    if h_out and h_out.get("point") is not None and h_out.get("price") is not None:
                        pt = float(h_out["point"])
                        if spread_pts is None:
                            spread_pts = pt
                        home_sp_offers.append({
                            "book": book_label,
                            "price": int(h_out["price"]),
                            "opp_price": int(a_out["price"]) if a_out and a_out.get("price") is not None else None,
                        })
                    if a_out and a_out.get("point") is not None and a_out.get("price") is not None:
                        away_sp_offers.append({
                            "book": book_label,
                            "price": int(a_out["price"]),
                            "opp_price": int(h_out["price"]) if h_out and h_out.get("price") is not None else None,
                        })
                elif mk == "totals":
                    o_out = next((o for o in outs if (o.get("name") or "").lower() == "over"), None)
                    u_out = next((o for o in outs if (o.get("name") or "").lower() == "under"), None)
                    if o_out and o_out.get("point") is not None and o_out.get("price") is not None:
                        pt = float(o_out["point"])
                        if total_pts is None:
                            total_pts = pt
                        over_offers.append({
                            "book": book_label,
                            "price": int(o_out["price"]),
                            "opp_price": int(u_out["price"]) if u_out and u_out.get("price") is not None else None,
                        })
                    if u_out and u_out.get("point") is not None and u_out.get("price") is not None:
                        under_offers.append({
                            "book": book_label,
                            "price": int(u_out["price"]),
                            "opp_price": int(o_out["price"]) if o_out and o_out.get("price") is not None else None,
                        })

    if spread_pts is None and total_pts is None:
        return extract_espn_fallback_markets(espn_comp)

    return {
        "spread_pts": spread_pts,
        "total_pts": total_pts,
        "home_sp_offers": home_sp_offers,
        "away_sp_offers": away_sp_offers,
        "over_offers": over_offers,
        "under_offers": under_offers,
    }


def _extract_box_player_stat(summary: dict, pid: str, pname: str, stat: str) -> float:
    players_blk = (summary or {}).get("boxscore", {}).get("players", [])
    target_norm = normalize_name(pname)
    for tb in players_blk:
        sg = (tb.get("statistics") or [{}])[0]
        names = [str(n).upper() for n in (sg.get("names") or [])]
        if not names:
            continue
        i_p = names.index("PTS") if "PTS" in names else -1
        i_r = names.index("REB") if "REB" in names else -1
        i_a = names.index("AST") if "AST" in names else -1
        i_3 = next((idx for idx, n in enumerate(names) if n in ("3PT", "3PM")), -1)
        for ae in (sg.get("athletes") or []):
            ath = ae.get("athlete") or {}
            if (pid and str(ath.get("id")) == str(pid)) or (
                target_norm and normalize_name(ath.get("displayName", "")) == target_norm
            ):
                s = ae.get("stats") or []
                pts = _parse_stat_num(s[i_p]) if 0 <= i_p < len(s) else 0.0
                reb = _parse_stat_num(s[i_r]) if 0 <= i_r < len(s) else 0.0
                ast = _parse_stat_num(s[i_a]) if 0 <= i_a < len(s) else 0.0
                tpm = _parse_stat_num(s[i_3]) if 0 <= i_3 < len(s) else 0.0
                if stat == "PTS":
                    return pts
                if stat == "REB":
                    return reb
                if stat == "AST":
                    return ast
                if stat == "3PM":
                    return tpm
                if stat == "PRA":
                    return pts + reb + ast
    return 0.0


def _find_matching_event(events_map: dict, gid: str, away_short: str, home_short: str):
    if gid and gid in events_map:
        return events_map[gid]
    a_up = (away_short or "").upper()
    h_up = (home_short or "").upper()
    for ev in events_map.values():
        comp = (ev.get("competitions") or [{}])[0]
        comps = comp.get("competitors") or []
        away_abbr = next((c.get("team", {}).get("abbreviation", "").upper() for c in comps if c.get("homeAway") == "away"), "")
        home_abbr = next((c.get("team", {}).get("abbreviation", "").upper() for c in comps if c.get("homeAway") == "home"), "")
        if (a_up and away_abbr == a_up) or (h_up and home_abbr == h_up):
            return ev
    return None


def append_and_grade_history(nba_players: list[dict], nba_games: list[dict]) -> None:
    existing = load_existing_json_list(HISTORY_FILE)
    ledger = {row["id"]: row for row in existing if isinstance(row, dict) and row.get("id")}
    now_utc = datetime.datetime.now(datetime.timezone.utc)
    today_ymd = now_utc.strftime("%Y%m%d")
    today_iso = now_utc.strftime("%Y-%m-%d")
    now_ms = int(now_utc.timestamp() * 1000)

    for g in (nba_games or []):
        if not g:
            continue
        away_lbl = g.get("away_abbr") or g.get("away_short") or "AWY"
        home_lbl = g.get("home_abbr") or g.get("home_short") or "HOM"
        if g.get("has_line") and g.get("spread_pick"):
            odds = g.get("best_odds") if g.get("best_odds") is not None else -110
            prob = float(g.get("spread_cover_pct") or 50)
            ev_pct = calc_ev_pct(prob, odds)
            if ev_pct >= 3.0:
                uid = f"NBA-{g.get('id')}-ats"
                ledger.setdefault(uid, {
                    "id": uid,
                    "dateYmd": today_ymd,
                    "dateIso": today_iso,
                    "dateStr": today_iso[5:],
                    "ts": now_ms,
                    "sport": "NBA",
                    "marketType": "SPREADS",
                    "gameId": str(g.get("id") or ""),
                    "awayShort": away_lbl,
                    "homeShort": home_lbl,
                    "gameLabel": f"{away_lbl} @ {home_lbl}",
                    "badge": "NBA Spread",
                    "title": g["spread_pick"],
                    "pickText": g["spread_pick"],
                    "book": g.get("best_book") or "Consensus",
                    "oddsAm": odds,
                    "probPct": prob,
                    "evPct": ev_pct,
                    "qualified": ev_pct >= 8.0 and prob >= 60.0,
                    "hit": None,
                    "unitDelta": 0.0,
                    "finalText": "Awaiting result",
                })
        if g.get("has_total") and g.get("total_pick"):
            odds = g.get("total_best_odds") if g.get("total_best_odds") is not None else (g.get("best_odds") or -110)
            prob = float(g.get("total_cover_pct") or 50)
            ev_pct = calc_ev_pct(prob, odds)
            if ev_pct >= 3.0:
                uid = f"NBA-{g.get('id')}-total"
                tp = g["total_pick"]
                ledger.setdefault(uid, {
                    "id": uid,
                    "dateYmd": today_ymd,
                    "dateIso": today_iso,
                    "dateStr": today_iso[5:],
                    "ts": now_ms,
                    "sport": "NBA",
                    "marketType": "TOTALS",
                    "gameId": str(g.get("id") or ""),
                    "awayShort": away_lbl,
                    "homeShort": home_lbl,
                    "gameLabel": f"{away_lbl} @ {home_lbl}",
                    "badge": "NBA Total",
                    "title": f"{away_lbl}/{home_lbl} {tp}",
                    "side": "U" if str(tp).startswith("U") else "O",
                    "line": float(g.get("over_under") or 0),
                    "book": g.get("total_best_book") or g.get("best_book") or "Consensus",
                    "oddsAm": odds,
                    "probPct": prob,
                    "evPct": ev_pct,
                    "qualified": ev_pct >= 8.0 and prob >= 60.0,
                    "hit": None,
                    "unitDelta": 0.0,
                    "finalText": "Awaiting result",
                })

    for p in (nba_players or []):
        if not p or not p.get("player") or not p.get("best_prop"):
            continue
        m = p["best_prop"]
        odds = m.get("best_odds") if m.get("best_odds") is not None else -110
        prob = float(m.get("prob") or 50)
        ev_pct = calc_ev_pct(prob, odds)
        if ev_pct < 3.0:
            continue
        uid = f"PROP-{p.get('game_id')}-{p.get('id')}"
        ledger.setdefault(uid, {
            "id": uid,
            "dateYmd": today_ymd,
            "dateIso": today_iso,
            "dateStr": today_iso[5:],
            "ts": now_ms,
            "sport": "PROPS",
            "marketType": "PROPS",
            "gameId": str(p.get("game_id") or ""),
            "playerId": str(p.get("id") or ""),
            "playerName": p["player"],
            "awayShort": p.get("opponent") or "",
            "homeShort": p.get("team") or "",
            "gameLabel": f"{p.get('opponent', '')} @ {p.get('team', '')}",
            "badge": "NBA Prop",
            "title": f"{p['player']} {m.get('market', '')}",
            "stat": m.get("stat") or "PTS",
            "side": m.get("side") or "O",
            "line": float(m.get("line") or 0),
            "book": m.get("best_book") or "PrizePicks",
            "oddsAm": odds,
            "probPct": prob,
            "evPct": ev_pct,
            "qualified": ev_pct >= 8.0 and prob >= 60.0,
            "hit": None,
            "unitDelta": 0.0,
            "finalText": "Awaiting result",
        })

    pending_dates = {
        str(r["dateYmd"]).replace("-", "")
        for r in ledger.values()
        if r.get("hit") is None and r.get("dateYmd")
    }
    for offset in (-1, 0):
        pending_dates.add((now_utc + datetime.timedelta(days=offset)).strftime("%Y%m%d"))

    nba_events, box_cache = {}, {}
    for d in sorted(pending_dates):
        for ev in fetch_espn_scoreboard(d):
            eid = str(ev.get("id") or "")
            if eid:
                nba_events[eid] = ev

    for r in ledger.values():
        if r.get("hit") is not None:
            continue
        ev = _find_matching_event(nba_events, str(r.get("gameId") or ""), r.get("awayShort", ""), r.get("homeShort", ""))
        if not ev or (ev.get("status") or {}).get("type", {}).get("state") != "post":
            continue
        comp = (ev.get("competitions") or [{}])[0]
        comps = comp.get("competitors") or []
        away_c = next((c for c in comps if c.get("homeAway") == "away"), {})
        home_c = next((c for c in comps if c.get("homeAway") == "home"), {})
        a_s = float(away_c.get("score") or 0)
        h_s = float(home_c.get("score") or 0)
        a_abbr = away_c.get("team", {}).get("abbreviation") or r.get("awayShort", "AWY")
        h_abbr = home_c.get("team", {}).get("abbreviation") or r.get("homeShort", "HOM")
        dec = american_to_decimal(r.get("oddsAm", -110))

        if r.get("sport") == "PROPS":
            ev_id = str(ev.get("id"))
            if ev_id not in box_cache:
                box_cache[ev_id] = fetch_espn_summary(ev_id)
            actual = _extract_box_player_stat(
                box_cache[ev_id], str(r.get("playerId") or ""), r.get("playerName", ""), r.get("stat", "PTS")
            )
            tgt = float(r.get("line") or 0)
            hit = (actual < tgt) if r.get("side") == "U" else (actual > tgt)
            r["hit"] = hit
            r["unitDelta"] = round(dec - 1.0, 2) if hit else -1.0
            r["finalText"] = f"Actual {actual} vs {tgt} {r.get('stat', 'PTS')}"
        elif r.get("marketType") == "TOTALS":
            comb = a_s + h_s
            tgt = float(r.get("line") or 0)
            hit = (comb > tgt) if r.get("side") == "O" else (comb < tgt)
            r["hit"] = hit
            r["unitDelta"] = round(dec - 1.0, 2) if hit else -1.0
            r["finalText"] = f"{a_abbr} {int(a_s)} - {h_abbr} {int(h_s)} • Tot {int(comb)} vs {tgt}"
        else:
            parts = str(r.get("pickText") or r.get("title") or "").split(" ")
            ln = float(parts[-1]) if parts and re.match(r"^[-+]?\d+(?:\.\d+)?$", parts[-1]) else 0.0
            tm = " ".join(parts[:-1])
            marg = (h_s + ln - a_s) if tm in (r.get("homeShort"), h_abbr) else (a_s + ln - h_s)
            hit = marg > 0
            r["hit"] = hit
            r["unitDelta"] = round(dec - 1.0, 2) if hit else -1.0
            r["finalText"] = f"{a_abbr} {int(a_s)} - {h_abbr} {int(h_s)} (Final)"

    sorted_rows = sorted(ledger.values(), key=lambda x: x.get("ts", 0), reverse=True)
    with open(HISTORY_FILE, "w", encoding="utf-8") as f:
        json.dump(sorted_rows, f, indent=2)
    print(f"Updated {HISTORY_FILE} ({len(sorted_rows)} total records).")


def run_slate():
    us_now = datetime.datetime.now(ZoneInfo("America/New_York"))
    generated_at = us_now.strftime("%b %d, %I:%M %p ET")

    prev_games_list = load_existing_json_list("nba_games_slate.json")
    prev_props_list = load_existing_json_list("nba_props_slate.json")
    prev_games_by_id = {str(g.get("id")): g for g in prev_games_list if isinstance(g, dict) and g.get("id")}
    prev_props_by_gid = defaultdict(list)
    for pr in prev_props_list:
        if isinstance(pr, dict) and pr.get("game_id"):
            prev_props_by_gid[str(pr.get("game_id"))].append(pr)

    events = fetch_slate_events(us_now)
    odds_games = fetch_odds_api_games()
    grouped_pp_props = fetch_prizepicks_nba_props()
    team_ratings = fetch_team_ratings_map()
    bbr_map = fetch_bbr_team_ratings()

    nba_games_slate = []
    nba_props_slate = []

    for ev in events:
        espn_gid = str(ev.get("id", ""))
        status_obj = (ev.get("status") or {}).get("type") or {}
        game_state = status_obj.get("state", "pre")
        tipoff_lbl = status_obj.get("shortDetail", "Today")

        comp = (ev.get("competitions") or [{}])[0]
        competitors = comp.get("competitors") or []
        home_c = next((c for c in competitors if c.get("homeAway") == "home"), {})
        away_c = next((c for c in competitors if c.get("homeAway") == "away"), {})

        home_team = home_c.get("team", {}).get("displayName", "Home")
        away_team = away_c.get("team", {}).get("displayName", "Away")
        home_abbr = home_c.get("team", {}).get("abbreviation", "HOM")
        away_abbr = away_c.get("team", {}).get("abbreviation", "AWY")
        home_tid = str(home_c.get("team", {}).get("id", ""))
        away_tid = str(away_c.get("team", {}).get("id", ""))

        matched_odds = match_odds_event(home_team, away_team, odds_games)
        mkt_data = extract_real_game_markets(matched_odds, comp)

        h_rat = team_ratings.get(home_tid, {"ppg": 114.0, "oppg": 114.0, "pace": 99.0})
        a_rat = team_ratings.get(away_tid, {"ppg": 114.0, "oppg": 114.0, "pace": 99.0})

        h_bbr = bbr_map.get(home_abbr.upper(), {})
        a_bbr = bbr_map.get(away_abbr.upper(), {})
        h_nudge = float(h_bbr.get("nudge", 0.0))
        a_nudge = float(a_bbr.get("nudge", 0.0))

        rating_note = build_bbr_rating_note(home_abbr, h_nudge, away_abbr, a_nudge)

        home_proj = round(((h_rat["ppg"] + a_rat["oppg"]) / 2.0) + 1.5 + h_nudge - (a_nudge * 0.5), 1)
        away_proj = round(((a_rat["ppg"] + h_rat["oppg"]) / 2.0) - 1.5 + a_nudge - (h_nudge * 0.5), 1)
        total_proj = round(home_proj + away_proj, 1)
        exp_pace = round((h_rat["pace"] + a_rat["pace"]) / 2.0, 1)

        has_line = mkt_data["spread_pts"] is not None
        has_total = mkt_data["total_pts"] is not None
        prev_game = prev_games_by_id.get(espn_gid)

        if not has_line and not has_total and prev_game and (prev_game.get("has_line") or prev_game.get("has_total")):
            preserved_game = dict(prev_game)
            preserved_game["tipoff"] = tipoff_lbl
            preserved_game["generated_at"] = generated_at
            nba_games_slate.append(preserved_game)
            if prev_props_by_gid.get(espn_gid):
                nba_props_slate.extend(prev_props_by_gid[espn_gid])
            continue

        home_spread = mkt_data["spread_pts"] if has_line else 0.0
        over_under = mkt_data["total_pts"] if has_total else 0.0

        proj_margin_home = home_proj - away_proj
        market_margin_home = -home_spread if has_line else proj_margin_home
        edge_pts = round(abs(proj_margin_home - market_margin_home), 1)

        if has_line:
            if proj_margin_home >= market_margin_home:
                spread_pick = f"{home_abbr} {home_spread:+g}".replace("+-", "-")
                sp_offers = mkt_data["home_sp_offers"]
                sp_prob = calc_side_prob_pct(proj_margin_home, market_margin_home, "O", 11.5)
            else:
                away_spread = round(-home_spread, 1)
                spread_pick = f"{away_abbr} {away_spread:+g}".replace("+-", "-")
                sp_offers = mkt_data["away_sp_offers"]
                sp_prob = calc_side_prob_pct(-proj_margin_home, -market_margin_home, "O", 11.5)
        else:
            spread_pick = f"{home_abbr} PK"
            sp_offers = []
            sp_prob = 50.0

        sp_meta = compute_no_vig_and_best(sp_offers, sp_prob)

        if has_total:
            if total_proj >= over_under:
                total_pick = f"O {over_under}"
                tot_offers = mkt_data["over_offers"]
                tot_prob = calc_side_prob_pct(total_proj, over_under, "O", 13.0)
            else:
                total_pick = f"U {over_under}"
                tot_offers = mkt_data["under_offers"]
                tot_prob = calc_side_prob_pct(total_proj, over_under, "U", 13.0)
            total_edge_pts = round(abs(total_proj - over_under), 1)
        else:
            total_pick = "No Total"
            tot_offers = []
            tot_prob = 50.0
            total_edge_pts = 0.0

        tot_meta = compute_no_vig_and_best(tot_offers, tot_prob)
        favored_team = home_abbr if home_proj >= away_proj else away_abbr
        favored_prob = calc_side_prob_pct(
            home_proj - away_proj if home_proj >= away_proj else away_proj - home_proj,
            0.0,
            "O",
            11.5,
        )

        nba_games_slate.append({
            "id": espn_gid,
            "away_team": away_team,
            "home_team": home_team,
            "away_abbr": away_abbr,
            "home_abbr": home_abbr,
            "away_short": away_abbr,
            "home_short": home_abbr,
            "tipoff": tipoff_lbl,
            "has_line": has_line,
            "has_total": has_total,
            "market_line": f"{home_abbr} {home_spread:+g}".replace("+-", "-") if has_line else "PK",
            "over_under": over_under,
            "away_proj": away_proj,
            "home_proj": home_proj,
            "total_proj": total_proj,
            "exp_pace": exp_pace,
            "edge_pts": edge_pts,
            "total_edge_pts": total_edge_pts,
            "spread_pick": spread_pick,
            "total_pick": total_pick,
            "spread_cover_pct": sp_prob,
            "total_cover_pct": tot_prob,
            "favored_team": favored_team,
            "favored_prob": favored_prob,
            "best_book": sp_meta["best_book"],
            "best_odds": sp_meta["best_odds"],
            "no_vig_odds": sp_meta["no_vig_odds"],
            "no_vig_prob": sp_meta["no_vig_prob"],
            "market_ev_pct": sp_meta["market_ev_pct"],
            "total_best_book": tot_meta["best_book"],
            "total_best_odds": tot_meta["best_odds"],
            "total_no_vig_odds": tot_meta["no_vig_odds"],
            "total_no_vig_prob": tot_meta["no_vig_prob"],
            "total_market_ev_pct": tot_meta["market_ev_pct"],
            "game_total": over_under,
            "eighty_two_note": rating_note,
            "generated_at": generated_at,
        })

        if not grouped_pp_props and game_state != "pre" and prev_props_by_gid.get(espn_gid):
            nba_props_slate.extend(prev_props_by_gid[espn_gid])
            continue

        roster = {}
        roster.update(fetch_team_roster(away_tid, away_abbr))
        roster.update(fetch_team_roster(home_tid, home_abbr))

        props_by_player = defaultdict(list)
        for (offer_p_norm, stat_code, line_val), book_dict in grouped_pp_props.items():
            if offer_p_norm in roster:
                props_by_player[offer_p_norm].append((stat_code, line_val, book_dict))

        for p_norm, player_market_entries in props_by_player.items():
            p_info = roster.get(p_norm)
            if not p_info or not str(p_info.get("id", "")).isdigit():
                continue

            glog = fetch_player_last10_logs(p_info["id"])
            if glog["games"] < 3 or glog["avg_min"] < 10.0:
                continue

            opp_abbr = away_abbr if p_info["team"] == home_abbr else home_abbr
            all_props = []

            for stat_code, line_val, book_dict in player_market_entries:
                vals = glog["stats"].get(stat_code) or []
                if not vals:
                    continue
                mu, sd = mean_and_std(vals)

                over_offers = []
                under_offers = []
                for b_label, sides in book_dict.items():
                    if sides.get("over_odds") is not None:
                        over_offers.append({"book": b_label, "price": sides["over_odds"], "opp_price": sides.get("under_odds")})
                    if sides.get("under_odds") is not None:
                        under_offers.append({"book": b_label, "price": sides["under_odds"], "opp_price": sides.get("over_odds")})

                _, short_lbl = PROP_MARKET_MAP.get(
                    next((k for k, v in PROP_MARKET_MAP.items() if v[0] == stat_code), "player_points"),
                    (stat_code, stat_code),
                )

                for side_code, side_offers in (("O", over_offers), ("U", under_offers)):
                    if not side_offers:
                        continue
                    prob_pct = calc_side_prob_pct(mu, line_val, side_code, sd)
                    odds_info = compute_no_vig_and_best(side_offers, prob_pct)
                    dots, hit_str, hits_cnt = build_streak_info(vals, line_val, side_code)
                    all_props.append({
                        "stat": stat_code,
                        "market": f"{side_code} {line_val} {short_lbl}",
                        "side": side_code,
                        "line": line_val,
                        "proj": mu,
                        "prob": prob_pct,
                        "hits": hits_cnt,
                        "hit_str": hit_str,
                        "dots": dots,
                        "best_book": odds_info["best_book"],
                        "best_odds": odds_info["best_odds"],
                        "no_vig_odds": odds_info["no_vig_odds"],
                        "no_vig_prob": odds_info["no_vig_prob"],
                        "market_ev_pct": odds_info["market_ev_pct"],
                    })

            if not all_props:
                continue

            all_props.sort(key=lambda x: x["market_ev_pct"], reverse=True)
            best_prop = all_props[0]
            has_under = any(x["side"] == "U" for x in all_props)

            nba_props_slate.append({
                "id": p_info["id"],
                "player": p_info["player"],
                "team": p_info["team"],
                "opponent": opp_abbr,
                "game_id": espn_gid,
                "game_total": over_under,
                "avg_min": glog["avg_min"],
                "has_under": has_under,
                "best_prop": best_prop,
                "all_props": all_props,
                "alt_props": [],
                "tags": [best_prop["best_book"], f"No-Vig {fmt_american(best_prop['no_vig_odds'])}"],
                "eighty_two_note": rating_note,
                "generated_at": generated_at,
            })

    if not nba_props_slate and events:
        print("PrizePicks returned 0 matched props; falling back to ESPN roster L10 projections.")
        min_line_floors = {"PTS": 6.5, "REB": 2.5, "AST": 1.5, "3PM": 1.5, "PRA": 10.5}
        for ev in events:
            espn_gid = str(ev.get("id", ""))
            comp = (ev.get("competitions") or [{}])[0]
            comps = comp.get("competitors") or []
            home_c = next((c for c in comps if c.get("homeAway") == "home"), {})
            away_c = next((c for c in comps if c.get("homeAway") == "away"), {})
            home_abbr = home_c.get("team", {}).get("abbreviation", "HOM")
            away_abbr = away_c.get("team", {}).get("abbreviation", "AWY")
            home_tid = str(home_c.get("team", {}).get("id", ""))
            away_tid = str(away_c.get("team", {}).get("id", ""))
            game_row = next((g for g in nba_games_slate if str(g.get("id")) == espn_gid), {})
            over_under = float(game_row.get("over_under") or 0.0)

            roster = {}
            roster.update(fetch_team_roster(away_tid, away_abbr))
            roster.update(fetch_team_roster(home_tid, home_abbr))

            for p_info in list(roster.values()):
                if not str(p_info.get("id", "")).isdigit():
                    continue
                glog = fetch_player_last10_logs(p_info["id"])
                if glog["games"] < 3 or glog["avg_min"] < 18.0:
                    continue
                opp_abbr = away_abbr if p_info["team"] == home_abbr else home_abbr
                all_props = []
                for stat_code, short_lbl in [("PTS", "Pts"), ("REB", "Reb"), ("AST", "Ast"), ("3PM", "3PM"), ("PRA", "PRA")]:
                    vals = glog["stats"].get(stat_code) or []
                    if not vals:
                        continue
                    mu, sd = mean_and_std(vals)
                    floor_line = min_line_floors[stat_code]
                    if mu < (floor_line - 0.5):
                        continue
                    line_val = max(floor_line, round(mu * 2.0) / 2.0)
                    if line_val == int(line_val):
                        line_val += 0.5
                    for side_code in ("O", "U"):
                        prob_pct = calc_side_prob_pct(mu, line_val, side_code, sd)
                        dots, hit_str, hits_cnt = build_streak_info(vals, line_val, side_code)
                        all_props.append({
                            "stat": stat_code,
                            "market": f"{side_code} {line_val} {short_lbl}",
                            "side": side_code,
                            "line": line_val,
                            "proj": mu,
                            "prob": prob_pct,
                            "hits": hits_cnt,
                            "hit_str": hit_str,
                            "dots": dots,
                            "best_book": "ESPN L10",
                            "best_odds": -110,
                            "no_vig_odds": -110,
                            "no_vig_prob": prob_pct,
                            "market_ev_pct": calc_ev_pct(prob_pct, -110),
                        })
                if all_props:
                    all_props.sort(key=lambda x: x["market_ev_pct"], reverse=True)
                    best_prop = all_props[0]
                    nba_props_slate.append({
                        "id": p_info["id"],
                        "player": p_info["player"],
                        "team": p_info["team"],
                        "opponent": opp_abbr,
                        "game_id": espn_gid,
                        "game_total": over_under,
                        "avg_min": glog["avg_min"],
                        "has_under": True,
                        "best_prop": best_prop,
                        "all_props": all_props,
                        "alt_props": [],
                        "tags": ["ESPN L10", f"No-Vig {fmt_american(best_prop['no_vig_odds'])}"],
                        "eighty_two_note": game_row.get("eighty_two_note", ""),
                        "generated_at": generated_at,
                    })

    with open("nba_games_slate.json", "w", encoding="utf-8") as f:
        json.dump(nba_games_slate, f, indent=2)

    with open("nba_props_slate.json", "w", encoding="utf-8") as f:
        json.dump(nba_props_slate, f, indent=2)

    append_and_grade_history(nba_props_slate, nba_games_slate)

    print(f"Wrote {len(nba_games_slate)} games and {len(nba_props_slate)} active prop players ({generated_at}).")


if __name__ == "__main__":
    run_slate()
