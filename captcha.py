import random
import secrets

CHARS = "23456789ABCDEFGHJKLMNPQRSTUVWXYZ"


def random_code(length=4):
    return "".join(secrets.choice(CHARS) for _ in range(length))


def render_svg(code, width=132, height=46):
    parts = [
        '<svg xmlns="http://www.w3.org/2000/svg" width="{}" height="{}" viewBox="0 0 {} {}">'.format(
            width, height, width, height
        ),
        '<rect width="{}" height="{}" fill="#f1f5f9"/>'.format(width, height),
    ]

    for _ in range(4):
        x1, y1 = random.randint(0, width), random.randint(0, height)
        x2, y2 = random.randint(0, width), random.randint(0, height)
        color = random.choice(["#c7d2fe", "#bae6fd", "#fbcfe8", "#bbf7d0"])
        parts.append(
            '<line x1="{}" y1="{}" x2="{}" y2="{}" stroke="{}" stroke-width="1.4" opacity="0.9"/>'.format(
                x1, y1, x2, y2, color
            )
        )

    for _ in range(26):
        x, y = random.randint(0, width), random.randint(0, height)
        parts.append('<circle cx="{}" cy="{}" r="{}" fill="#cbd5e1"/>'.format(x, y, random.choice([1, 1, 1.5])))

    step = width / (len(code) + 1)
    for index, char in enumerate(code):
        x = step * (index + 1)
        y = height / 2 + random.randint(-4, 4)
        rotate = random.randint(-18, 18)
        color = random.choice(["#1e293b", "#334155", "#1d4ed8", "#0f766e"])
        parts.append(
            '<text x="{:.1f}" y="{:.1f}" fill="{}" font-family="Consolas, monospace" font-size="23" '
            'font-weight="700" text-anchor="middle" transform="rotate({} {:.1f} {:.1f})">{}</text>'.format(
                x, y, color, rotate, x, y, char
            )
        )

    parts.append("</svg>")
    return "".join(parts)
