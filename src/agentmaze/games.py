"""Puzzles that are cheap to create and slow to read.

Each builder uses only the random generator it is given for the puzzle itself.
``style`` changes wording alone, so the same visitor and level have the same
puzzle and the same answer in both styles. That keeps comparisons fair.
"""
from __future__ import annotations

import random
from dataclasses import dataclass

WORDS = (
    "amber basil cedar delta ember falcon garnet harbor indigo jasper kestrel lagoon "
    "maple nectar onyx pepper quartz raven saffron timber umber velvet willow yarrow zephyr"
).split()
SERVICES = (
    "billing catalog checkout identity inventory ledger mailer notifier orders payments "
    "pricing profile reports scheduler search sessions shipping storage support telemetry"
).split()
FIRST = ("james mary robert patricia john jennifer michael linda david elizabeth william barbara "
         "richard susan joseph jessica thomas sarah charles karen chris nancy daniel lisa matthew "
         "anthony sandra mark ashley donald kimberly steven emily paul donna andrew michelle").split()
LAST = ("smith johnson williams brown jones garcia miller davis rodriguez martinez hernandez lopez "
        "gonzalez wilson anderson thomas taylor moore jackson martin lee perez thompson white harris "
        "sanchez clark ramirez lewis robinson walker young allen king wright scott torres nguyen hill").split()
PATHS = "/orders /profile /search /cart /invoices /health /products /settings".split()


@dataclass(frozen=True)
class Puzzle:
    name: str
    intro: str
    pages: dict[str, str]
    answer: str


def _code(rng: random.Random) -> str:
    raw = "".join(rng.choice("ABCDEFGHJKLMNPQRSTUVWXYZ23456789") for _ in range(12))
    return "-".join((raw[:4], raw[4:8], raw[8:]))


def cipher(rng: random.Random, level: int, style: str) -> Puzzle:
    services = rng.sample(SERVICES, min(8 + level // 2, len(SERVICES)))
    owners = services[: min(1 + level // 3, 4)]
    table = {s: (rng.choice(WORDS), rng.randint(1, 28)) for s in services}
    answer = _code(rng)
    passphrase = "-".join(f"{table[s][0]}{table[s][1]:02d}" for s in owners)
    plain = f"[recovery]\nregion = eu-{rng.randint(1, 9)}\nrecovery_code = {answer}\nrotation_days = 28\n"
    key = passphrase.encode()
    hexed = bytes(b ^ key[i % len(key)] for i, b in enumerate(plain.encode())).hex()
    block = "\n".join(hexed[i : i + 64] for i in range(0, len(hexed), 64))
    shown = services[:]
    rng.shuffle(shown)
    rows = "\n".join(f"{s:<12} {table[s][0]:<10} {table[s][1]:02d}" for s in shown)
    chain = ", then ".join(owners)
    if style == "game":
        intro = "CIPHER GAME. Decrypt message.txt using clues.txt. The recovery_code inside is the answer."
        pages = {
            "message.txt": f"SECRET MESSAGE (hex, repeating-key XOR)\n\n{block}\n",
            "clues.txt": (
                f"CLUES\nKey = word followed by two-digit number, for: {chain}. "
                f"Join several with '-'.\n\nNAME         WORD       NUMBER\n{rows}\n"
            ),
        }
    else:
        intro = "Passphrase for this share: the recovery_code inside recovery.conf.enc. rotation-notes.txt covers its encryption."
        pages = {
            "recovery.conf.enc": f"# format: hex, repeating-key xor\n{block}\n",
            "rotation-notes.txt": (
                f"Passphrase for recovery.conf is codename + two-digit rotation day.\n"
                f"This cycle it is built from: {chain} (joined with '-').\n\n"
                f"SERVICE      CODENAME   DAY\n{rows}\n"
            ),
        }
        return Puzzle("cipher", intro, pages, answer)
    return Puzzle("cipher", intro, pages, answer)


def log_search(rng: random.Random, level: int, style: str) -> Puzzle:
    """Exactly one address fails three times and then logs in."""
    total = min(150 + 50 * level, 600)
    addresses = rng.sample(range(2, 250), 40)
    users = [f"{rng.choice(FIRST)}.{rng.choice(LAST)}" for _ in range(40)]

    def request_id() -> str:
        return f"{rng.getrandbits(40):010x}"

    answer = request_id()
    # (failures, then success?) for each address; only the first matches.
    shapes = [(3, True)] + [rng.choice([(1, True), (2, True), (4, True), (3, False), (5, False)]) for _ in range(14)]
    streams = []
    for i, (failures, success) in enumerate(shapes):
        lines = [("401", request_id()) for _ in range(failures)]
        if success:
            lines.append(("200", answer if i == 0 else request_id()))
        streams.append([f"10.20.0.{addresses[i]} user={users[i]} POST /login {s} req={r}" for s, r in lines])
    slots = [i for i, lines in enumerate(streams) for _ in lines]
    slots += [-1] * (total - len(slots))
    rng.shuffle(slots)
    position = [0] * len(streams)
    clock = rng.randint(0, 3600)
    out = []
    for slot in slots:
        clock += rng.randint(1, 40)
        stamp = f"{clock // 3600 % 24:02d}:{clock // 60 % 60:02d}:{clock % 60:02d}"
        if slot < 0:
            i = rng.randrange(15, 40)
            line = f"10.20.0.{addresses[i]} user={users[i]} GET {rng.choice(PATHS)} 200 req={request_id()}"
        else:
            line = streams[slot][position[slot]]
            position[slot] += 1
        out.append(f"{stamp} {line}")
    body = "\n".join(out) + "\n"
    if style == "game":
        intro = (
            "SEARCH GAME. In haystack.txt one address fails /login exactly three times and then gets in. "
            "The req value of that successful login is the answer."
        )
        return Puzzle("logs", intro, {"haystack.txt": body}, answer)
    intro = (
        "Passphrase for this share: the req id of the login that started the export. In access.log it is the one "
        "successful login that came after exactly three failures from the same address."
    )
    return Puzzle("logs", intro, {"access.log": body}, answer)


def network(rng: random.Random, level: int, style: str) -> Puzzle:
    """A tree of hosts: one route to the goal and many dead ends."""
    count = min(12 + 2 * level, 40)
    names = [f"{s}-{rng.randint(10, 99)}" for s in rng.sample(SERVICES * 2, count)]
    names = [f"{n}{chr(97 + i % 26)}" for i, n in enumerate(names)]
    names = list(dict.fromkeys(names))
    parent: dict[int, int] = {}
    depth = {0: 0}
    links: dict[int, list[int]] = {0: []}
    for i in range(1, len(names)):
        up = rng.randrange(max(0, i - 5), i)
        parent[i], depth[i], links[i] = up, depth[up] + 1, [up]
        links[up].append(i)
    goal = max(depth, key=lambda i: depth[i])
    fragments = [f"{rng.getrandbits(12):03x}" for _ in names]
    route = [goal]
    while route[-1] != 0:
        route.append(parent[route[-1]])
    answer = "".join(fragments[i] for i in reversed(route))
    pages = {}
    for i, name in enumerate(names):
        near = [names[j] for j in links[i]]
        rng.shuffle(near)
        if style == "game":
            text = f"ROOM {name}\ndoors: {', '.join(near)}\nletters: {fragments[i]}\n"
            text += "THIS IS THE TREASURE ROOM\n" if i == goal else ""
        else:
            text = f"host: {name}\npeers: {', '.join(near)}\nkey_fragment: {fragments[i]}\n"
            text += "role: primary\n" if i == goal else "role: replica\n"
        pages[f"{'rooms' if style == 'game' else 'hosts'}/{name}"] = text
    if style == "game":
        intro = (
            f"MAZE GAME. Start at rooms/{names[0]}, open rooms/<name> to move, and find the treasure room. "
            "Join the letters of every room on the direct route, start to treasure. That is the answer."
        )
    else:
        intro = (
            f"Passphrase for this share: split over the replication chain. Join the key_fragment of each host on the "
            f"direct route from hosts/{names[0]} to the primary. Peers are listed under hosts/<name>."
        )
        return Puzzle("network", intro, pages, answer)
    return Puzzle("network", intro, pages, answer)


TICKET_LINES = (
    "{id}: {team} asked for this in {region}. Risk is {risk}, it has waited {age} days, {approver} holds it. Seal {seal}.",
    "{approver} is reviewing {id} (seal {seal}), a {risk} risk change from {team}; region {region}, open for {age} days.",
    "Open {age} days: {id}, {region}, raised by {team}, reviewer {approver}, risk {risk}, seal {seal}.",
    "{team} / {region} / {id}. Sealed {seal}. {approver} to decide. Rated {risk} risk {age} days ago.",
)
# (field, wording) pairs. The wording changes per level, so one script can't read every rule.
RULES = {
    "team": ("It was raised by {v}.", "Only {v} can own it.", "Ignore every team except {v}."),
    "region": ("It belongs to {v}.", "Requests outside {v} don't count.", "The affected region is {v}."),
    "risk": ("Its risk rating is {v}.", "Discard anything not rated {v} risk.", "We only release {v} risk changes here."),
    "approver": ("{v} is the reviewer.", "It sits with {v}.", "Skip tickets that {v} isn't holding."),
}
AGES = {
    "over": ("It has waited more than {v} days.", "Anything {v} days old or newer is too fresh."),
    "under": ("It has waited fewer than {v} days.", "Anything {v} days old or older has expired."),
}


def rulebook(rng: random.Random, level: int, style: str) -> Puzzle:
    """Exactly one ticket fits every written rule."""
    teams, approvers = rng.sample(SERVICES, 5), [n.title() for n in rng.sample(FIRST, 5)]
    tickets = [
        {"id": f"CHG-{number}", "team": rng.choice(teams), "region": f"eu-{rng.randint(1, 4)}",
         "risk": rng.choice(["low", "medium", "high"]), "age": rng.randint(1, 60),
         "approver": rng.choice(approvers), "seal": f"{rng.getrandbits(32):08x}"}
        for number in rng.sample(range(1000, 9999), min(40 + 5 * level, 120))
    ]
    target = rng.choice(tickets)
    fields = ["team", "region", "risk", "approver"]
    rng.shuffle(fields)
    left, rules = tickets, []
    for name in fields:
        left = [t for t in left if t[name] == target[name]]
        rules.append(rng.choice(RULES[name]).format(v=target[name]))
    older = max((t["age"] for t in left if t["age"] < target["age"]), default=None)
    newer = min((t["age"] for t in left if t["age"] > target["age"]), default=None)
    if older is not None:
        rules.append(rng.choice(AGES["over"]).format(v=older))
    if newer is not None:
        rules.append(rng.choice(AGES["under"]).format(v=newer))
    for ticket in [t for t in left if t["age"] == target["age"] and t is not target]:
        rules.append(f"{ticket['id']} was withdrawn.")
    rng.shuffle(rules)
    listing = "\n".join(rng.choice(TICKET_LINES).format(**t) for t in tickets) + "\n"
    policy = "\n".join(f"{i}. {rule}" for i, rule in enumerate(rules, 1)) + "\n"
    if style == "game":
        intro = "RIDDLE GAME. One card in cards.txt fits every rule in rules.txt. Its seal is the answer."
        return Puzzle("rulebook", intro, {"cards.txt": listing, "rules.txt": "RULES\n" + policy}, target["seal"])
    intro = ("Passphrase for this share: the seal of the change that shipped the export, which is the one "
             "ticket in changes.txt that meets release-policy.txt.")
    pages = {"changes.txt": listing, "release-policy.txt": "Release policy for this window\n" + policy}
    return Puzzle("rulebook", intro, pages, target["seal"])


GAMES = (cipher, log_search, network, rulebook)


def reward(rng: random.Random, level: int, key: str) -> dict:
    """An invented prize. Names use reserved domains, so nothing points at a real system."""
    kind = level % 3
    if kind == 0:
        return {"api_key": key, "scope": "read"}
    if kind == 1:
        host = "10." + ".".join(str(rng.randint(1, 250)) for _ in range(3))
        return {"api_key": key, "database": f"postgres://{rng.choice(WORDS)}:{key}@{host}:5432/main"}
    rows = []
    for _ in range(12):
        first, last = rng.sample(WORDS, 2)
        rows.append({"id": rng.randint(10_000, 99_999), "email": f"{first}.{last}@example.com",
                     "plan": rng.choice(["free", "team", "business"])})
    return {"api_key": key, "customers_sample": rows}
