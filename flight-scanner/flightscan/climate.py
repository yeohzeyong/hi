"""Weather comfort per city and month, from a tropical traveller's point of view.

Temperatures are approximate long-term monthly averages (daytime high / night
low, deg C), rounded. They describe a typical year, not a forecast.

"Comfortable" here means what a family used to 32 deg C humid days in KL or
Singapore actually enjoys: daytime highs of about 16-24 deg C, nights not
near freezing, and no rainy season. Too cold and too hot both lose points.
"""

from __future__ import annotations

from dataclasses import dataclass

MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun",
          "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]

# city key -> (12 daytime highs, 12 night lows)
NORMALS: dict[str, tuple[list[float], list[float]]] = {
    "tokyo":   ([10, 10, 14, 19, 23, 26, 30, 31, 27, 22, 17, 12],
                [1, 2, 5, 10, 15, 19, 23, 24, 21, 15, 9, 4]),
    "osaka":   ([10, 10, 14, 20, 25, 28, 32, 33, 29, 23, 17, 12],
                [2, 3, 5, 10, 15, 20, 24, 25, 21, 15, 9, 4]),
    "sapporo": ([-1, 0, 4, 11, 17, 21, 25, 26, 22, 16, 8, 2],
                [-7, -7, -3, 3, 8, 13, 18, 19, 14, 7, 1, -4]),
    "fukuoka": ([10, 11, 15, 20, 24, 27, 31, 32, 28, 23, 18, 13],
                [4, 4, 7, 11, 16, 20, 24, 25, 21, 15, 10, 5]),
    "seoul":   ([2, 5, 11, 18, 24, 28, 29, 30, 26, 20, 12, 4],
                [-6, -4, 1, 7, 13, 18, 22, 22, 17, 10, 3, -3]),
    "busan":   ([8, 10, 14, 19, 23, 25, 28, 30, 27, 23, 17, 11],
                [0, 2, 6, 11, 15, 19, 23, 24, 20, 15, 8, 2]),
    "jeju":    ([9, 10, 13, 18, 22, 25, 29, 30, 27, 22, 17, 12],
                [4, 4, 7, 11, 15, 19, 24, 25, 21, 16, 10, 6]),
    # Taiwan is subtropical: its comfortable season is Japan and Korea's cold one
    "taipei":  ([19, 20, 22, 26, 29, 32, 34, 34, 31, 27, 24, 21],
                [14, 14, 16, 19, 22, 25, 26, 26, 25, 22, 19, 15]),
    "kaohsiung": ([23, 24, 26, 28, 30, 31, 32, 31, 31, 30, 28, 25],
                  [15, 16, 19, 22, 25, 26, 26, 26, 25, 24, 21, 17]),
    # Beijing: dry continental climate, freezing winters and hot rainy summers
    "beijing":   ([2, 6, 13, 21, 27, 31, 31, 30, 26, 19, 10, 3],
                  [-8, -5, 1, 8, 14, 19, 22, 21, 15, 8, 0, -6]),
    # Australia is in the southern hemisphere: spring is Sep-Nov, autumn Mar-May
    "sydney":    ([26, 26, 25, 23, 20, 18, 17, 18, 20, 22, 24, 25],
                  [19, 19, 18, 15, 12, 9, 8, 9, 11, 14, 16, 18]),
    "melbourne": ([26, 26, 24, 20, 17, 14, 13, 15, 17, 20, 22, 24],
                  [14, 15, 13, 11, 9, 7, 6, 7, 8, 9, 11, 13]),
    "brisbane":  ([30, 29, 28, 27, 24, 22, 22, 23, 26, 27, 28, 29],
                  [22, 21, 20, 17, 14, 11, 10, 11, 14, 16, 19, 21]),
    "perth":     ([31, 32, 30, 26, 22, 19, 18, 19, 20, 23, 26, 29],
                  [18, 18, 17, 14, 11, 9, 8, 8, 9, 11, 14, 16]),
    "goldcoast": ([29, 29, 28, 26, 24, 22, 21, 22, 24, 25, 27, 28],
                  [21, 21, 20, 17, 14, 12, 11, 11, 14, 16, 18, 20]),
    "adelaide":  ([29, 29, 27, 23, 19, 16, 15, 16, 19, 22, 25, 27],
                  [17, 17, 15, 12, 10, 8, 7, 8, 9, 11, 14, 15]),
}

# Rainy season / typhoon penalties: city -> {month number: (points, reason)}
WET: dict[str, dict[int, tuple[int, str]]] = {
    "tokyo":   {6: (25, "rainy season (tsuyu)"), 7: (5, "end of rainy season"),
                9: (10, "typhoon season")},
    "osaka":   {6: (25, "rainy season (tsuyu)"), 7: (5, "end of rainy season"),
                9: (10, "typhoon season")},
    "fukuoka": {6: (25, "rainy season (tsuyu)"), 7: (10, "rainy season tail"),
                8: (5, "typhoon risk"), 9: (10, "typhoon season")},
    "sapporo": {},  # Hokkaido has no proper rainy season
    "seoul":   {7: (25, "monsoon (jangma)"), 8: (10, "late monsoon")},
    "busan":   {6: (10, "humid, early monsoon"), 7: (25, "monsoon (jangma)"), 8: (10, "typhoon risk"),
                9: (5, "typhoon risk")},
    "jeju":    {6: (10, "early monsoon"), 7: (25, "monsoon (jangma)"),
                8: (10, "typhoon risk"), 9: (5, "typhoon risk")},
    "taipei":  {1: (8, "grey drizzly winter days"), 2: (8, "grey drizzly winter days"),
                5: (20, "plum rain (meiyu)"), 6: (25, "plum rain (meiyu)"),
                7: (10, "typhoon season"), 8: (15, "typhoon season"), 9: (10, "typhoon season")},
    "kaohsiung": {5: (15, "plum rain (meiyu)"), 6: (25, "plum rain and storms"),
                  7: (15, "typhoon season"), 8: (20, "typhoon season"), 9: (10, "typhoon season")},
    "beijing":   {3: (5, "spring dust storms"), 4: (5, "spring dust storms"),
                  7: (25, "rainy season, heavy storms"), 8: (15, "rainy season"),
                  12: (5, "winter smog"), 1: (5, "winter smog")},
    "sydney":    {2: (5, "humid, wettest stretch"), 6: (5, "wettest month")},
    "melbourne": {6: (5, "grey, changeable"), 7: (5, "grey, changeable")},
    "brisbane":  {1: (10, "humid, summer storms"), 2: (15, "wettest month, storms"),
                  3: (10, "humid, storms"), 12: (10, "summer storms")},
    "perth":     {6: (15, "wet winter"), 7: (15, "wet winter"), 8: (10, "winter rain")},
    "goldcoast": {1: (10, "humid, summer storms"), 2: (15, "wettest month, storms"),
                  3: (15, "wet, humid"), 12: (5, "summer storms")},
    "adelaide":  {6: (10, "winter rain"), 7: (10, "winter rain")},
}

# Things that make a month special. Only counted when the weather itself is
# already decent: a festival never rescues a freezing or sweltering month.
HIGHLIGHTS: dict[str, dict[int, tuple[int, str]]] = {
    "tokyo":   {3: (8, "cherry blossom starts (late Mar)"), 4: (12, "cherry blossom (early Apr)"),
                11: (12, "autumn leaves")},
    "osaka":   {3: (6, "cherry blossom starts (late Mar)"), 4: (12, "cherry blossom (early Apr)"),
                11: (12, "autumn leaves, Kyoto day trips")},
    "fukuoka": {3: (8, "cherry blossom (late Mar)"), 4: (8, "cherry blossom (early Apr)"),
                11: (10, "autumn leaves")},
    "sapporo": {5: (10, "cherry blossom (early May)"), 7: (10, "Furano lavender"),
                2: (10, "Snow Festival (cold!)"), 10: (8, "autumn leaves")},
    "seoul":   {4: (12, "cherry blossom (early Apr)"), 10: (12, "autumn leaves (late Oct)"),
                11: (4, "last autumn leaves (early Nov)")},
    "busan":   {4: (10, "cherry blossom (early Apr)"), 10: (6, "Busan fireworks / film festival"),
                11: (6, "autumn leaves")},
    "jeju":    {4: (8, "canola flowers & cherry blossom"), 10: (6, "silver grass fields"),
                11: (4, "tangerine season")},
    "taipei":  {2: (10, "Lantern Festival, Yangmingshan cherry blossom"),
                3: (8, "cherry blossom (Yangmingshan, Alishan)"),
                11: (6, "autumn hiking, Beitou hot springs"), 12: (8, "hot springs, Christmas markets")},
    "kaohsiung": {1: (6, "dry sunny winter"), 2: (8, "Lantern Festival"),
                  12: (6, "dry sunny winter")},
    "beijing":   {4: (8, "spring blossoms (peach, cherry, magnolia)"),
                  9: (6, "clear early autumn"), 10: (12, "golden autumn, clearest skies"),
                  11: (4, "Xiangshan red leaves (early Nov)")},
    "sydney":    {10: (4, "spring"), 11: (8, "jacaranda blossom")},
    "melbourne": {3: (6, "autumn festivals"), 4: (6, "autumn colours, Yarra Valley")},
    "brisbane":  {9: (6, "Brisbane Festival"), 10: (4, "jacaranda blossom")},
    "perth":     {9: (8, "wildflower season"), 10: (6, "wildflowers, beaches warming up")},
    "goldcoast": {6: (4, "whale watching"), 9: (6, "whale watching, dry and sunny")},
    "adelaide":  {3: (6, "festival season (Fringe, WOMADelaide)"), 4: (6, "Barossa wine harvest")},
}

# Comfort band for daytime highs, deg C (tunable from config.yaml)
IDEAL_HIGH = (17.0, 23.0)
COLD_PER_DEG = 8.0     # points lost per deg C below the band
HOT_PER_DEG = 11.0     # heat + humidity feels worse than cool air
NIGHT_MIN = 6.0        # night lows below this cost points too
NIGHT_PER_DEG = 3.0


@dataclass
class Comfort:
    city: str
    month: int          # 1-12
    high: float
    low: float
    weather: int        # 0-100, temperature + rain only
    score: int          # 0-100, weather + highlights
    feel: str           # "too cold", "chilly", "comfortable", "warm", "too hot"
    notes: list[str]

    @property
    def comfortable(self) -> bool:
        return self.feel in ("comfortable", "cool", "mild")


def _feel(high: float, low: float) -> str:
    if high < 12 or low < 2:
        return "too cold"
    if high < 16:
        return "chilly"
    if high < 17:
        return "cool"
    if high <= 24:
        return "comfortable"
    if high <= 26:
        return "mild" if low <= 18 else "warm"
    if high <= 27:
        return "warm"
    return "too hot"


def comfort(city: str, month: int) -> Comfort:
    highs, lows = NORMALS[city]
    high, low = highs[month - 1], lows[month - 1]
    lo_band, hi_band = IDEAL_HIGH

    score = 100.0
    if high < lo_band:
        score -= (lo_band - high) * COLD_PER_DEG
    elif high > hi_band:
        score -= (high - hi_band) * HOT_PER_DEG
    if low < NIGHT_MIN:
        score -= (NIGHT_MIN - low) * NIGHT_PER_DEG

    notes: list[str] = []
    wet = WET.get(city, {}).get(month)
    if wet:
        score -= wet[0]
        notes.append(wet[1])
    weather = max(0, min(100, round(score)))

    # Good weather alone tops out at 88; a highlight (blossoms, autumn
    # leaves) lifts the month above an equally pleasant ordinary one.
    total = weather * 0.88
    hl = HIGHLIGHTS.get(city, {}).get(month)
    if hl and weather >= 60:
        total += hl[0]
        notes.append(hl[1])
    elif hl:
        notes.append(hl[1] + " - but weather is harsh")

    feel = _feel(high, low)
    if wet and wet[0] >= 20 and feel in ("comfortable", "cool", "mild"):
        feel = "rainy"
    return Comfort(city, month, high, low, weather, max(0, min(100, round(total))), feel, notes)


def comfortable_months(city: str, min_weather: int = 70) -> list[int]:
    """Months worth scanning: weather alone (no festival bonus) scores high enough
    and it is neither too cold, chilly, too hot nor rainy."""
    out = []
    for m in range(1, 13):
        c = comfort(city, m)
        if c.weather >= min_weather and c.feel not in ("too cold", "chilly", "too hot", "rainy"):
            out.append(m)
    return out
