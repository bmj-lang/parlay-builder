from flask import Flask, jsonify, render_template, request
import requests
import os
from datetime import date

app = Flask(__name__)

@app.route("/")
def index():
	return render_template("index.html")

# ESPN sport/league slugs
LEAGUES = {
    "nba":   ("basketball", "nba"),
    "wnba":  ("basketball", "wnba"),
    "nfl":   ("football", "nfl"),
    "mlb":   ("baseball", "mlb"),
    "ncaab": ("basketball", "mens-college-basketball"),
    "ncaaw": ("basketball", "womens-college-basketball"),
    "ncaaf": ("football", "college-football"),
}

PROPLINE_SPORTS = {
    "nba":   "basketball_nba",
    "wnba":  "basketball_wnba",
    "nfl":   "football_nfl",
    "mlb":   "baseball_mlb",
    "ncaab": "basketball_ncaab",
    "ncaaw": "basketball_ncaaw",
    "ncaaf": "football_ncaaf",
}

PROPLINE_BASE = "https://api.prop-line.com/v1"
PROPLINE_KEY = os.environ.get("PROPLINE_API_KEY", "")   

def american_to_decimal(american):
    """Convert American odds to decimal."""
    if american is None:
        return None
    if american > 0:
        return 1 + american / 100
    return 1 + 100 / abs(american)

def decimal_to_implied(dec):
    return 1 / dec if dec else None

def devig(prob_home, prob_away):
    """Remove vig from two-way implied probabilities."""
    total = prob_home + prob_away
    return prob_home / total, prob_away / total

def devig_three(prob_over, prob_under, prob_home_ml):
    """For over/under: simple two-way de-vig."""
    total = prob_over + prob_under
    return prob_over / total, prob_under / total

def get_scoreboard(sport, league, date_str=None):
    url = f"https://site.api.espn.com/apis/site/v2/sports/{sport}/{league}/scoreboard"
    if date_str:
        url += f"?dates={date_str}"
    headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}
    r = requests.get(url, headers=headers, timeout=10)
    return r.json()

def get_odds(sport, league, event_id):
    url = (f"https://sports.core.api.espn.com/v2/sports/{sport}/leagues/"
           f"{league}/events/{event_id}/competitions/{event_id}/odds")
    headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}
    r = requests.get(url, headers=headers, timeout=10)
    return r.json()   

def propline_get_events(sport_slug):
    """List today's/upcoming events for a sport."""
    r = requests.get(f"{PROPLINE_BASE}/sports/{sport_slug}/events",
                     params={"apiKey": PROPLINE_KEY}, timeout=10)
    r.raise_for_status()
    return r.json()

def propline_get_odds(sport_slug, event_id=None, markets=None, bookmakers=None):
    """
    Get odds.
    - Without event_id: bulk game lines for the whole sport (1 request).
    - With event_id: full per-event odds including player props.
    """
    if event_id:
        url = f"{PROPLINE_BASE}/sports/{sport_slug}/events/{event_id}/odds"
    else:
        url = f"{PROPLINE_BASE}/sports/{sport_slug}/odds"

    params = {"apiKey": PROPLINE_KEY}
    if markets:
        params["markets"] = markets  # e.g. "h2h,spreads,totals,player_points"
    if bookmakers:
        params["bookmakers"] = bookmakers  # e.g. "draftkings,fanduel"

    r = requests.get(url, params=params, timeout=10)
    r.raise_for_status()
    return r.json()   

def build_legs(game, odds_data, sport, league):
    legs = []
    if not odds_data or "items" not in odds_data:
        return legs

    home_name = "?"
    away_name = "?"
    try:
        competitors = game["competitions"][0]["competitors"]
        if len(competitors) >= 2:
            home_name = competitors[1]["team"]["displayName"]
            away_name = competitors[0]["team"]["displayName"]
    except (KeyError, IndexError, TypeError):
        pass

    for entry in odds_data["items"]:
        provider = entry.get("provider", {}).get("name", "Unknown")
        if "Live" in provider:
            continue

        # Moneyline
        away_ml = entry.get("awayTeamOdds", {}).get("moneyLine")
        home_ml = entry.get("homeTeamOdds", {}).get("moneyLine")
        if away_ml and home_ml:
            away_dec = american_to_decimal(away_ml)
            home_dec = american_to_decimal(home_ml)
            away_imp = decimal_to_implied(away_dec)
            home_imp = decimal_to_implied(home_dec)
            fair_away, fair_home = devig(away_imp, home_imp)

            legs.append({
                "type": "moneyline", "team": "home",
                "label": f"{home_name} ML",
                "american": home_ml, "decimal": round(home_dec, 4),
                "fair_prob": round(fair_home, 4),
                "ev": round(fair_home * home_dec - 1, 4), "provider": provider
            })
            legs.append({
                "type": "moneyline", "team": "away",
                "label": f"{away_name} ML",
                "american": away_ml, "decimal": round(away_dec, 4),
                "fair_prob": round(fair_away, 4),
                "ev": round(fair_away * away_dec - 1, 4), "provider": provider
            })

        # Spread
        away_spread_val = entry.get("awayTeamOdds", {}).get("current", {}).get("pointSpread", {}).get("alternateDisplayValue", "")
        home_spread_val = entry.get("homeTeamOdds", {}).get("current", {}).get("pointSpread", {}).get("alternateDisplayValue", "")
        away_spread_odds = entry.get("awayTeamOdds", {}).get("spreadOdds")
        home_spread_odds = entry.get("homeTeamOdds", {}).get("spreadOdds")

        if away_spread_val and home_spread_val and away_spread_odds and home_spread_odds:
            away_s_dec = american_to_decimal(away_spread_odds)
            home_s_dec = american_to_decimal(home_spread_odds)
            away_s_imp = decimal_to_implied(away_s_dec)
            home_s_imp = decimal_to_implied(home_s_dec)
            fair_as, fair_hs = devig(away_s_imp, home_s_imp)

            legs.append({
                "type": "spread", "team": "home",
                "label": f"{home_name} {home_spread_val}",
                "american": home_spread_odds, "decimal": round(home_s_dec, 4),
                "fair_prob": round(fair_hs, 4),
                "ev": round(fair_hs * home_s_dec - 1, 4), "provider": provider
            })
            legs.append({
                "type": "spread", "team": "away",
                "label": f"{away_name} {away_spread_val}",
                "american": away_spread_odds, "decimal": round(away_s_dec, 4),
                "fair_prob": round(fair_as, 4),
                "ev": round(fair_as * away_s_dec - 1, 4), "provider": provider
            })

        # Total
        total = entry.get("overUnder")
        over_odds = entry.get("overOdds")
        under_odds = entry.get("underOdds")

        if total is not None and over_odds and under_odds:
            over_dec = american_to_decimal(over_odds)
            under_dec = american_to_decimal(under_odds)
            over_imp = decimal_to_implied(over_dec)
            under_imp = decimal_to_implied(under_dec)
            fair_over, fair_under = devig(over_imp, under_imp)

            legs.append({
                "type": "total", "side": "over",
                "label": f"Over {total}",
                "american": over_odds, "decimal": round(over_dec, 4),
                "fair_prob": round(fair_over, 4),
                "ev": round(fair_over * over_dec - 1, 4), "provider": provider
            })
            legs.append({
                "type": "total", "side": "under",
                "label": f"Under {total}",
                "american": under_odds, "decimal": round(under_dec, 4),
                "fair_prob": round(fair_under, 4),
                "ev": round(fair_under * under_dec - 1, 4), "provider": provider
            })
    return legs      

@app.route("/api/legs/<league>")
def legs(league):
    if league not in LEAGUES:
        return jsonify({"error": "Unknown league"}), 400
    sport, lg = LEAGUES[league]
    sb = get_scoreboard(sport, lg)
    events = sb.get("events", [])
    result = []
    for ev in events:
        eid = ev.get("id")
        status = ev.get("status", {}).get("type", {}).get("state", "").lower()
        if status != "pre":
            continue
        home = ev.get("competitions", [{}])[0].get("competitors", [])
        home_name = home[1].get("team", {}).get("displayName", "?") if len(home) > 1 else "?"
        away_name = home[0].get("team", {}).get("displayName", "?") if home else "?"

        odds = get_odds(sport, lg, eid)
        ev_legs = build_legs(ev, odds, sport, lg)
        result.append({
            "event_id": eid,
            "away": away_name, "home": home_name,
            "date": ev.get("date"),
            "legs": ev_legs
        })
    return jsonify(result)

@app.route("/api/leagues")
def leagues():
    return jsonify(list(LEAGUES.keys()))

@app.route("/api/propline/events/<league>")
def propline_events(league):
    """List upcoming games for a league."""
    if league not in PROPLINE_SPORTS:
        return jsonify({"error": "Unknown league"}), 400
    sport_slug = PROPLINE_SPORTS[league]
    events = propline_get_events(sport_slug)
    return jsonify(events)

@app.route("/api/propline/odds/<league>")
def propline_odds_bulk(league):
    """
    Bulk game lines (h2h, spreads, totals) for ALL games in one request.
    Use this to get the full slate cheaply.
    """
    if league not in PROPLINE_SPORTS:
        return jsonify({"error": "Unknown league"}), 400
    sport_slug = PROPLINE_SPORTS[league]
    data = propline_get_odds(sport_slug, markets="h2h,spreads,totals")
    return jsonify(data)

@app.route("/api/propline/odds/<league>/<int:event_id>")
def propline_odds_event(league, event_id):
    """
    Full odds for ONE game, including player props.
    Pass ?markets=player_points,player_rebounds to get specific props.
    """
    if league not in PROPLINE_SPORTS:
        return jsonify({"error": "Unknown league"}), 400
    sport_slug = PROPLINE_SPORTS[league]
    markets = request.args.get("markets", None)  # optional query param
    bookmakers = request.args.get("bookmakers", None)
    data = propline_get_odds(sport_slug, event_id=event_id,
                             markets=markets, bookmakers=bookmakers)
    return jsonify(data)

@app.route("/api/debug/<league>/<event_id>")
def debug_odds(league, event_id):
    if league not in LEAGUES:
        return jsonify({"error": "Unknown league"}), 400
    sport, lg = LEAGUES[league]
    url = (f"https://sports.core.api.espn.com/v2/sports/{sport}/leagues/"
           f"{league}/events/{event_id}/competitions/{event_id}/odds")
    r = requests.get(url, timeout=10)
    return jsonify({
        "status_code": r.status_code,
        "url": url,
        "response": r.json() if r.headers.get("content-type","").startswith("application/json") else r.text[:500]
    })      

if __name__ == "__main__":
	app.run(port=int(os.environ.get("PORT", 5000)), debug=False)   