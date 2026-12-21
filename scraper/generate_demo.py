"""Offline UI fixtures only. All statistics and team assignments are fictional."""
from random import Random
from fetch_data import RULES, save

NAMES = {
    "cs2": "ZywOo donk m0NESY NiKo ropz sh1ro b1t frozen w0nderful device",
    "valorant": "Aspas ZmjjKK t3xture something TenZ Derke Boaster Less Jinggg zekken",
}

if __name__ == "__main__":
    rng = Random(42)
    for game, names in NAMES.items():
        players = []
        for i, name in enumerate(names.split()):
            p = {"id": f"demo-{game}-{i}", "Name": name, "Team": f"Demo {i % 5 + 1}"}
            for key, (a, b, _) in RULES[game].items():
                p[key] = round(a + (b - a) * (0.93 - i * .045 + rng.uniform(-.07, .07)), 2)
            players.append(p)
        save(game, players, demo=True)
