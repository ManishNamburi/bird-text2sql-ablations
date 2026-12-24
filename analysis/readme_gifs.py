"""Rebuild the README animations from the recorded experiments, without inference."""
import json
from bisect import bisect_right
from functools import lru_cache
from pathlib import Path

import matplotlib
import pandas as pd
from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[1]
FONTS = Path(matplotlib.get_data_path()) / "fonts" / "ttf"
BG, TRACK, DIM, FG = "#0c1829", "#253850", "#b3c6da", "#f5f9ff"
MINT, BLUE, GOLD, GREY = "#5ce3c2", "#88b9ff", "#ffbf73", "#617893"
WIDTH = 1120
STEPS = [
    ("C0-ddl", "Schema only"), ("C1-bird", "Column descriptions"),
    ("C3-fused", "Column profiles"), ("C4-linked", "Schema linking"),
    ("C6-vote", "Majority vote"), ("C7", "SQL checks"),
]


@lru_cache(None)
def font(size, bold):
    name = "DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf"
    return ImageFont.truetype(str(FONTS / name), size)


def label(draw, x, y, text, size=23, color=FG, bold=False, anchor="lm"):
    style = font(size, bold)
    box = draw.textbbox((x, y), text, font=style, anchor=anchor)
    assert 0 <= box[0] and box[2] <= WIDTH, text
    draw.text((x, y), text, fill=color, font=style, anchor=anchor)


def canvas(height, context, title):
    frame = Image.new("RGB", (WIDTH, height), BG)
    draw = ImageDraw.Draw(frame)
    label(draw, 40, 38, context, 20, MINT, True)
    label(draw, 40, 91, title, 38, FG, True)
    return frame, draw


def save(name, sequence):
    # One palette keeps static text identical across frames for GIF compression.
    frames, delays = [], []
    for frame, delay in sequence:
        if not frames:
            palette = frame.quantize(colors=224)
        frames.append(frame.quantize(palette=palette, dither=Image.Dither.NONE))
        delays.append(delay)
    path = ROOT / "docs" / "figures" / (name + ".gif")
    frames[0].save(path, save_all=True, append_images=frames[1:], duration=list(delays),
                   loop=0, disposal=1, optimize=True)
    print(f"{path.name}  {len(frames)} frames  {path.stat().st_size:,} bytes")


def paired(old, new):
    # Row-major by question ID. Keep positions fixed even as the focus changes.
    outcomes = (2 * old.ex + new.match).tolist()
    groups = [
        (3, BLUE, "Both correct"), (1, MINT, "Only Qwen 4 correct"),
        (2, GOLD, "Only Qwen 3.5 correct"), (0, GREY, "Both missed"),
    ]
    gain = new.match.sum() - old.ex.sum()
    previous = None
    for focus, hold in [(None, 2900), (3, 1400), (1, 2100), (2, 2100), (0, 1400)]:
        frame, d = canvas(486, "BIRD MINIDEV    /    150 QUESTIONS    /    SCHEMA + HINTS",
                          f"Qwen 4 NanoPlus solved {gain} more questions")
        for row, (code, color, text) in enumerate(groups):
            y = 174 + row * 65
            if focus == code:
                d.rounded_rectangle((608, y-30, 1080, y+30), 10, TRACK)
            label(d, 707, y, str(outcomes.count(code)), 35, color if code else DIM, True, "rm")
            label(d, 734, y, text, 26, FG if focus in (None, code) else DIM)
            for i, outcome in enumerate(outcomes):
                if outcome != code:
                    continue
                x, cy = 53 + 35*(i % 15), 152 + 27*(i // 15)
                ink = color if focus in (None, code) else TRACK
                if code in (1, 2):
                    d.rounded_rectangle((x-11, cy-11, x+11, cy+11), 5, ink)
                    d.line((x-6, cy, x+6, cy), BG, 3)
                    if code == 1:
                        d.line((x, cy-6, x, cy+6), BG, 3)
                elif code == 3:
                    d.ellipse((x-9, cy-9, x+9, cy+9), ink)
                else:
                    d.ellipse((x-8, cy-8, x+8, cy+8), outline=ink, width=3)
        d.line((40, 426, 1080, 426), TRACK, 2)
        label(d, 40, 455, "One mark per question", 21, DIM)
        label(d, 1080, 455, f"Qwen 3.5   {old.ex.sum()} / 150      →      Qwen 4   {new.match.sum()} / 150",
              23, FG, True, "rm")
        if previous is not None:
            for step in range(1, 5):
                yield Image.blend(previous, frame, step / 5), 60
        else:
            overview = frame
        yield frame, hold
        previous = frame
    for step in range(1, 5):
        yield Image.blend(previous, overview, step / 5), 60


def pipeline(configs):
    rows = [configs[key] for key, _ in STEPS]
    for active, current in enumerate(rows):
        frame, d = canvas(533, "QWEN 3.5 9B    /    150 QUESTIONS    /    NO HINTS",
                          "What changed at each step?")
        label(d, 40, 151, "PIPELINE STEP", 19, DIM, True)
        label(d, 410, 151, "CORRECT OUT OF 150", 19, MINT, True)
        label(d, 758, 151, "MEAN SECONDS / QUERY", 19, GOLD, True)
        for i, ((key, name), row) in enumerate(zip(STEPS, rows)):
            y = 198 + 47*i
            if i == active:
                d.rounded_rectangle((23, y-22, 1096, y+22), 8, "#1a3247")
                d.rectangle((23, y-16, 27, y+16), MINT)
            label(d, 40, y, key[:2], 23, MINT if i == active else DIM, True)
            label(d, 102, y, name, 23)
            count, seconds = row.ex.sum(), row.latency_ms.mean()/1000
            for x, value, fraction, color in [(410, str(count), count/150, MINT),
                                              (758, f"{seconds:.1f}", seconds/60, GOLD)]:
                d.rounded_rectangle((x, y-7, x+225, y+7), 6, TRACK)
                d.rounded_rectangle((x, y-7, x+round(225*fraction), y+7), 5, color)
                label(d, x+310, y, value, 25, FG, True, "rm")
        if active:
            delta = current.ex - rows[active-1].ex
            caption = (f"Compared with {STEPS[active-1][0][:2]}      "
                       f"{(delta == 1).sum()} newly correct      "
                       f"{(delta == -1).sum()} newly wrong      "
                       f"{delta.sum():+d} net")
        else:
            caption = "The baseline uses table definitions alone."
        d.line((40, 470, 1080, 470), TRACK, 2)
        label(d, 40, 501, caption, 24, FG, True)
        yield frame, 2300


def latency(old, new):
    # Empirical CDF. Each jump represents an actual query completion.
    series = [(sorted(data.latency_ms), name, color)
              for data, name, color in [(old, "Qwen 3.5", BLUE), (new, "Qwen 4 NanoPlus", MINT)]]
    for t in [100, *range(1, 100)]:
        ms = t * 500
        frame, d = canvas(488, "M3 PRO    /    150 QUESTIONS PER DEPLOYMENT    /    SCHEMA + HINTS",
                          "How long did it take to generate SQL?")
        for n in [0, 50, 100, 150]:
            y = 380 - n*1.5
            d.line((100, y, 1060, y), TRACK, 2)
            label(d, 82, y, str(n), 20, DIM, anchor="rm")
        for s in range(0, 51, 5):
            label(d, 100+s*19.2, 410, f"{s}s", 19, DIM, anchor="mm")
        x = 100 + ms * .0192
        d.line((x, 140, x, 380), DIM, 2)
        for i, (times, name, color) in enumerate(series):
            count = bisect_right(times, ms)
            points = [(100, 380)]
            for j, when in enumerate(times[:count]):
                xx = 100 + when * .0192
                points.extend([(xx, 380-j*1.5), (xx, 380-(j+1)*1.5)])
            yy = 380-count*1.5
            d.line(points + [(x, yy)], color, 5)
            d.ellipse((x-7, yy-7, x+7, yy+7), color)
            label(d, 40+i*364, 454, f"{name}    {count}", 24, color, True)
        label(d, 1080, 454, f"{ms/1000:.1f} seconds", 23, FG, True, "rm")
        yield frame, {10: 1600, 20: 1100, 40: 1300, 100: 2800}.get(t, 70)


def walkthrough(results):
    """C7, question 1464. Stage details transcribed from the local experiment 05 trace."""
    row = results[(results.question_id == 1464) & (results.config == "C7")].squeeze()
    assert row.db_id == "student_club" and row.llm_calls == 5 + 3 + 3 and row.ex == 1
    stages = [
        ("Question", "Who received funds on September 9, 2019?",
         "Return each student’s full name and the amount received."),
        ("Retrieve", "Find columns by meaning and stored values",
         "member   →   first_name, last_name       income   →   date_received, amount"),
        ("5 drafts", "Link six columns across two tables",
         "All five drafts join   income.link_to_member   =   member.member_id"),
        ("3 queries", "Generate three candidates",
         "All three combine first_name and last_name into one field."),
        ("3 fixes", "Split the name into two columns",
         "The SQL check flags concatenation. Each candidate gets one revision."),
        ("Vote", "All three queries return the same two payments",
         "The voter selects the first query. Its rows match the reference."),
    ]
    xs = [96, 277, 460, 646, 834, 1024]
    # Each branch represents a real draft, candidate or correction in this trace.
    levels = [[207], [207], [137, 172, 207, 242, 277], [152, 207, 262], [152, 207, 262], [207]]
    def connector(i, a, b):
        # All five drafts contribute to one schema before the three final queries.
        points = []
        for step in range(41):
            t = step / 40
            start, end, u = a, b, t
            if i == 3:
                if t <= 0.5:
                    end, u = 207, 2*t
                else:
                    start, u = 207, 2*t-1
            x = xs[i-1] + (xs[i]-xs[i-1])*t
            y = start + (end-start)*u*u*(3-2*u)
            points.append((round(x), round(y)))
        return points

    for active, (_, headline, detail) in enumerate(stages):
        frame, d = canvas(518, "QWEN 3.5 9B    /    M3 PRO    /    QUESTION 1464",
                          "From question to SQL")
        label(d, 1080, 38, "C7    /    NO HINTS", 20, DIM, True, "rm")
        label(d, 1080, 91, f"{row.llm_calls:.0f} calls    ·    {row.latency_ms/1000:.1f} s",
              25, GOLD, True, "rm")
        paths = []
        for i in range(1, len(xs)):
            left, right = levels[i-1], levels[i]
            for j in range(max(len(left), len(right))):
                points = connector(i, left[j % len(left)], right[j % len(right)])
                d.line(points, "#398779" if i <= active else TRACK, 3)
                if i == active + 1:
                    paths.append(points)
        for i, (x, ys) in enumerate(zip(xs, levels)):
            ink = GOLD if i == active else MINT if i < active else DIM
            for y in ys:
                if i == 2:
                    d.rounded_rectangle((x-27, y-13, x+27, y+13), 5, BG, ink, 2)
                    d.line((x-17, y-3, x+16, y-3), ink, 2)
                    d.line((x-17, y+4, x+4, y+4), ink, 2)
                elif i in (3, 4):
                    d.rounded_rectangle((x-38, y-20, x+38, y+20), 9, BG, ink, 2)
                    if i == 3:
                        label(d, x, y, "SQL", 21, ink, True, "mm")
                    else:
                        d.line([(x-11, y), (x-3, y+8), (x+12, y-8)], ink, 4)
                else:
                    d.rounded_rectangle((x-44, y-39, x+44, y+39), 14, BG, ink, 3)
                    if i == 1:
                        d.rectangle((x-23, y-19, x+23, y+19), outline=ink, width=2)
                        for dy in (-7, 6):
                            d.line((x-23, y+dy, x+23, y+dy), ink, 2)
                        d.line((x-7, y-19, x-7, y+19), ink, 2)
                    else:
                        label(d, x, y, "?" if i == 0 else "3/3", 35 if i == 0 else 27, ink, True, "mm")
            label(d, x, 322, stages[i][0], 23, ink, True, "mm")
        d.line((40, 359, 1080, 359), TRACK, 2)
        label(d, 40, 400, f"0{active+1}", 29, GOLD, True)
        label(d, 106, 400, headline, 29, FG, True)
        label(d, 40, 460, detail, 24, BLUE)
        yield frame, 2500 if active == 5 else 2140
        if paths:
            for step in range(10, 31, 2):
                pulse = frame.copy()
                pen = ImageDraw.Draw(pulse)
                for path in paths:
                    x, y = path[step]
                    pen.ellipse((x-5, y-5, x+5, y+5), MINT)
                yield pulse, 40


def main():
    ids = sorted(json.loads((ROOT / "data/subset_ids.json").read_text())["eval"])
    assert len(set(ids)) == len(ids) == 150
    results = pd.read_csv(ROOT / "results/per_question.csv")
    configs = {}
    for key, _ in STEPS + [("C0-ddl+hints", "")]:
        rows = results[results.config == key].set_index("question_id").sort_index()
        assert rows.index.tolist() == ids and rows.ex.isin([0, 1]).all()
        configs[key] = rows
    old = configs["C0-ddl+hints"]
    new = pd.read_csv(ROOT / "results/qwen4_nanoplus_eval.csv", index_col="question_id").sort_index()
    assert new.index.tolist() == ids and new.match.isin([0, 1]).all()
    assert new[["db_id", "difficulty"]].equals(old[["db_id", "difficulty"]])
    for data in (old, new):
        assert data.latency_ms.between(0, 50000).all(), "Extend the latency axis"
    save("question-to-sql", walkthrough(results))
    save("paired-answers", paired(old, new))
    save("pipeline-steps", pipeline(configs))
    save("query-latency", latency(old, new))


if __name__ == "__main__":
    main()
