from flask import Flask, jsonify, render_template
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
    r = requests.get(url, timeout=10)
    return r.json()

def get_odds(sport, league, event_id):
    url = (f"https://sports.core.api.espn.com/v2/sports/{sport}/leagues/"
           f"{league}/events/{event_id}/competitions/{event_id}/odds")
    r = requests.get(url, timeout=10)
    return r.json()

def build_legs(game, odds_data, sport, league):
    """Extract ML, spread, and total legs from a game's odds."""
    legs = []
    if not odds_data or "odds" not in odds_data:
        return legs

    for entry in odds_data["odds"]:
        provider = entry.get("provider", {}).get("name", "Unknown")
        details = entry.get("details", [])
        if not details:
            continue
        d = details[0]

        # Moneyline
        home_ml = d.get("homeTeamMoneyline")
        away_ml = d.get("awayTeamMoneyline")
        if home_ml and away_ml:
            home_dec = american_to_decimal(home_ml)
            away_dec = american_to_decimal(away_ml)
            home_imp = decimal_to_implied(home_dec)
            away_imp = decimal_to_implied(away_dec)
            fair_home, fair_away = devig(home_imp, away_imp)

            home_ev = fair_home * home_dec - 1
            away_ev = fair_away * away_dec - 1

            legs.append({
                "type": "moneyline", "team": "home",
                "label": f"{d.get('homeTeam',{}).get('displayName','?')} ML",
                "american": home_ml, "decimal": round(home_dec, 4),
                "fair_prob": round(fair_home, 4),
                "ev": round(home_ev, 4), "provider": provider
            })
            legs.append({
                "type": "moneyline", "team": "away",
                "label": f"{d.get('awayTeam',{}).get('displayName','?')} ML",
                "american": away_ml, "decimal": round(away_dec, 4),
                "fair_prob": round(fair_away, 4),
                "ev": round(away_ev, 4), "provider": provider
            })

        # Spread
        home_spread = d.get("homeTeamSpread")
        away_spread = d.get("awayTeamSpread")
        home_spread_odds = d.get("homeTeamSpreadOdds")
        away_spread_odds = d.get("awayTeamSpreadOdds")
        if home_spread is not None and home_spread_odds and away_spread_odds:
            home_s_dec = american_to_decimal(home_spread_odds)
            away_s_dec = american_to_decimal(away_spread_odds)
            home_s_imp = decimal_to_implied(home_s_dec)
            away_s_imp = decimal_to_implied(away_s_dec)
            fair_hs, fair_as = devig(home_s_imp, away_s_imp)

            legs.append({
                "type": "spread", "team": "home",
                "label": f"{d.get('homeTeam',{}).get('displayName','?')} {home_spread:+.1f}",
                "american": home_spread_odds, "decimal": round(home_s_dec, 4),
                "fair_prob": round(fair_hs, 4),
                "ev": round(fair_hs * home_s_dec - 1, 4), "provider": provider
            })
            legs.append({
                "type": "spread", "team": "away",
                "label": f"{d.get('awayTeam',{}).get('displayName','?')} {away_spread:+.1f}",
                "american": away_spread_odds, "decimal": round(away_s_dec, 4),
                "fair_prob": round(fair_as, 4),
                "ev": round(fair_as * away_s_dec - 1, 4), "provider": provider
            })

        # Total (O/U)
        total = d.get("total")
        over_odds = d.get("overOdds")
        under_odds = d.get("underOdds")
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
        status = ev.get("status", {}).get("type", {}).get("name", "").lower()
        if status not in ("pre", "scheduled"):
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

if __name__ == "__main__":
	app.run(port=int(os.environ.get("PORT", 5000)), debug=False)   