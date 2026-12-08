"""Concrete poll choices. Filler options and repeats are refused."""

from __future__ import annotations

import re

from furbyland_adventure.errors import ConfigError
from furbyland_adventure.textutil import clean_whitespace

# Stock filler from the first template, plus close cousins.
_BANNED = {
    "press onward",
    "press on",
    "press ahead",
    "continue",
    "continue on",
    "keep going",
    "keep on",
    "keep moving",
    "keep walking",
    "keep at it",
    "go forward",
    "go on",
    "go ahead",
    "go onwards",
    "carry on",
    "carry onward",
    "push ahead",
    "push on",
    "wait and see",
    "wait and watch",
    "wait it out",
    "just wait",
    "see what happens",
    "do nothing",
    "move ahead",
    "move forward",
    "move on",
    "walk on",
    "march on",
    "forge ahead",
    "soldier on",
    "stay the course",
    "proceed",
    "advance",
    "onward",
    "try a new path",
    "try another path",
    "try something new",
    "try something else",
    "ask the court",
}

_GENERIC_VERBS = {
    "press",
    "continue",
    "proceed",
    "advance",
    "wait",
    "carry",
    "push",
    "keep",
    "move",
    "march",
    "forge",
}
_GENERIC_OBJECTS = {
    "",
    "on",
    "onward",
    "ahead",
    "forward",
    "going",
    "way",
    "path",
    "course",
    "something",
    "else",
    "more",
    "it",
    "along",
    "nothing",
}
_SKIP_WORDS = {
    "the",
    "a",
    "an",
    "to",
    "with",
    "for",
    "at",
    "on",
    "in",
    "of",
    "and",
    "under",
    "behind",
    "by",
    "for",
    "around",
    "into",
    "through",
    "past",
    "from",
    "over",
    "near",
    "new",
    "spare",
    "golden",
    "sleeping",
    "sealed",
    "lost",
    "tiny",
    "blue",
    "silver",
    "royal",
    "another",
    "next",
    "other",
    "same",
    "old",
    "little",
    "small",
    "some",
}

# Each line is one concrete action. Verb and first real noun must be unique
# across the whole pool so a long story never repeats a near-duplicate.
_POOL = (
    "Bribe the gnome with cake",
    "Climb the crystal tree",
    "Search the hollow log",
    "Ask the lantern fox",
    "Open the music box",
    "Follow the moonmoths",
    "Taste the glowing dew",
    "Wake the stone choir",
    "Read the moss map",
    "Trade a silver bell",
    "Peek in the well",
    "Befriend the puffowl",
    "Cross the glass brook",
    "Light the blue lantern",
    "Hum the lost chorus",
    "Check the queen mirror",
    "Sniff the bakery air",
    "Question the pantry cat",
    "Borrow the star compass",
    "Knock on the oak door",
    "Feed the bridge wrens",
    "Dance with fireflies",
    "Listen under the ferns",
    "Chase the golden bee",
    "Inspect the cushion",
    "Shake the pollen bell",
    "Enter the echo cave",
    "Trust the singing rain",
    "Gather moonlit petals",
    "Question the hedge knight",
    "Follow the cake crumbs",
    "Climb the ivy stairs",
    "Search the crown vault",
    "Ask the clockwork mouse",
    "Open the velvet curtain",
    "Taste the honey rain",
    "Wake the dreaming roses",
    "Read the bark runes",
    "Trade ribbons for a clue",
    "Peek behind the tapestry",
    "Befriend the pond duck",
    "Cross the mushroom ring",
    "Hum to the locked gate",
    "Question the night watch",
    "Borrow the map beetle",
    "Knock at the tea shop",
    "Feed crumbs to the wrens",
    "Dance the court waltz",
    "Listen at the keyhole",
    "Open the tiny drawer",
    "Chase a drifting ribbon",
    "Ask the fountain statue",
    "Search the button jar",
    "Climb the library ladder",
    "Follow the bell chimes",
    "Taste the sugar snow",
    "Wake the quilted bear",
    "Read the recipe scroll",
    "Trade jokes for a hint",
    "Peek into the aviary",
    "Befriend a lost slipper",
    "Cross the marble hall",
    "Light the portrait eyes",
    "Hum the throne tune",
    "Check the glove drawer",
    "Sniff the old perfume",
    "Question the seamstress",
    "Borrow the looking glass",
    "Knock on the nursery",
    "Feed the koi a crumb",
    "Dance around the maypole",
    "Listen to the chimney",
    "Open the spice cupboard",
    "Chase the paper crane",
    "Ask the garden gnome",
    "Search the toy chest",
    "Climb the banner pole",
    "Follow the pastry scent",
    "Taste the starberry jam",
    "Wake the napping herald",
    "Read the guest book",
    "Trade a button for news",
    "Peek under the throne",
    "Befriend the cellar moth",
    "Cross the velvet rope",
    "Light the east window",
    "Hum with the choir",
    "Check the scepter case",
    "Sniff the ink stains",
    "Question the royal baker",
    "Borrow a page lantern",
    "Knock thrice on the gate",
    "Feed the moat swans",
    "Dance on the balcony",
    "Listen in the gallery",
    "Open the sealed letter",
    "Chase the wind chime",
    "Ask the painted queen",
    "Search the music room",
    "Climb the observatory",
    "Follow the comet dust",
    "Taste the moonmilk",
    "Wake the clock tower",
    "Read the comet chart",
    "Trade a rhyme for aid",
    "Peek through the hedge",
    "Befriend the stable pony",
    "Cross the drawbridge",
    "Light the beacon fire",
    "Hum the lullaby lock",
    "Check the armory ribbons",
    "Sniff the cedar chest",
    "Question the court jester",
    "Borrow the echo shell",
    "Knock on the green door",
    "Feed berries to the fawn",
    "Dance in the ballroom",
    "Listen by the fountain",
    "Open the puzzle box",
    "Chase the floating crown",
    "Ask the wise old owl",
    "Search the greenhouse",
    "Climb the spiral stair",
    "Follow the silver thread",
    "Taste the rain syrup",
    "Wake the sleeping harp",
    "Read the star atlas",
    "Trade a story for a key",
    "Peek in the dovecote",
    "Befriend the kitchen imp",
    "Cross the lily pads",
    "Light the hedge maze",
    "Check the secret panel",
    "Sniff the spice wind",
    "Question the gate captain",
    "Borrow the queen cloak",
    "Knock on the moon door",
    "Feed the nightingales",
    "Dance with the shadows",
    "Listen to the floorboards",
    "Open the crystal locket",
    "Chase the loose feather",
    "Ask the river stones",
    "Search the attic trunks",
    "Climb the willow",
    "Follow the drumbeat",
    "Taste the cloud candy",
    "Wake the marble lions",
    "Read the tapestry",
    "Trade a glove for a map",
    "Peek past the waterfall",
    "Befriend the miller",
    "Cross the rope bridge",
    "Light the wishing well",
    "Hum the password",
    "Check the jewel case",
    "Sniff the rose maze",
    "Question the choir master",
    "Borrow the flying rug",
    "Knock at the bakery",
    "Feed the palace mice",
    "Dance the ribbon reel",
    "Listen under the stairs",
    "Open the locket clasp",
    "Chase the comet mouse",
    "Ask the mirror twin",
    "Search the cloakroom",
    "Climb the bell tower",
    "Follow the harp notes",
    "Taste the sun honey",
    "Wake the dream moths",
    "Read the floor mosaic",
    "Peek in the puppet box",
    "Befriend the page boy",
    "Cross the star bridge",
    "Light three blue candles",
    "Hum to the crystal",
    "Check the nugget case",
    "Sniff the golden dust",
    "Question the fox queen",
    "Borrow the sniff hound",
    "Knock on the tree house",
    "Feed pie to the badger",
    "Dance the leaf waltz",
    "Listen in the hollow",
    "Open the acorn door",
    "Chase the glitter fox",
    "Ask the oldest tree",
    "Search the mushroom ring",
    "Follow the dew path",
    "Taste the brook water",
    "Wake the fern spirits",
    "Read the leaf letters",
    "Trade a song for shelter",
    "Peek in the owl nest",
    "Befriend the hedgehog",
    "Cross the stepping stones",
    "Light the path lanterns",
    "Hum back to the echo",
    "Check the hiding stump",
    "Sniff the pine honey",
    "Question the wood sprites",
    "Borrow a firefly lamp",
    "Knock the hollow tree",
    "Feed cake to the gnome",
    "Dance the mushroom ring",
    "Listen for the nugget",
    "Open the glitter chest",
    "Chase the last sparkle",
    "Ask the crown shadow",
    "Search the throne room",
    "Climb the dais steps",
    "Follow the returning bees",
    "Taste the victory tart",
    "Wake the cheering bells",
    "Read the final riddle",
    "Trade the clue for truth",
    "Peek beside the dais",
    "Befriend the last guard",
    "Cross the final hall",
    "Light the nugget alcove",
    "Hum the homecoming",
    "Check the velvet pillow",
    "Sniff the warm gold",
    "Question the loyal sprite",
    "Borrow the true crown",
    "Knock on the vault door",
    "Feed joy to the court",
    "Dance the home waltz",
    "Listen for a soft chime",
    "Open the golden case",
    "Ask the nugget itself",
    "Search the ribbon drawer",
    "Climb the pastry shelf",
    "Follow the cocoa scent",
    "Taste the royal cocoa",
    "Wake the dough golem",
    "Read the icing script",
    "Trade a tart for gossip",
    "Peek in the oven light",
    "Befriend the sugar imp",
    "Cross the flour drift",
    "Light the bakery hearth",
    "Hum the mixing song",
    "Check the sprinkle tin",
    "Sniff the cinnamon bin",
    "Question the candy cook",
    "Borrow the rolling pin",
    "Knock on the pie safe",
    "Feed icing to the bird",
    "Dance the batter jig",
    "Listen by the kettle",
    "Open the recipe tin",
    "Chase the rolling bun",
    "Ask the bread sprite",
    "Search the jam cellar",
    "Climb the cookie rack",
    "Follow the vanilla steam",
    "Taste the lemon curd",
    "Wake the sleeping yeast",
    "Read the baker's slate",
    "Trade a muffin for a map",
    "Peek under the pie lid",
    "Befriend the oven cat",
    "Cross the sugar bridge",
    "Light a birthday candle",
    "Hum the tea-time tune",
    "Check the honey pot",
    "Sniff the orange peel",
    "Question the tea steward",
    "Borrow the silver tongs",
    "Knock on the pantry door",
    "Feed crusts to the mice",
    "Dance around the table",
    "Listen at the dumbwaiter",
    "Open the sealed jar",
    "Chase the runaway cherry",
    "Ask the marmalade jar",
    "Search the spice rack",
    "Climb the wine ladder",
    "Follow the steam whistle",
    "Taste the plum butter",
    "Wake the clockwork whisk",
    "Read the menu board",
    "Trade a scone for news",
)


def normalize_option(text: str) -> str:
    cleaned = clean_whitespace(text).casefold()
    cleaned = re.sub(r"[^a-z0-9\s]", "", cleaned)
    return re.sub(r"\s+", " ", cleaned).strip()


def option_key(text: str) -> tuple[str, str]:
    """Main verb plus the first real object, for near-duplicate checks."""
    words = normalize_option(text).split()
    if not words:
        return ("", "")
    verb = words[0]
    nouns = [word for word in words[1:] if word not in _SKIP_WORDS]
    return (verb, nouns[0] if nouns else "")


def is_banned_option(text: str) -> bool:
    """True for filler such as 'Press onward' or 'Keep going'."""
    norm = normalize_option(text)
    if not norm or norm in _BANNED:
        return True
    for phrase in _BANNED:
        if norm.startswith(phrase + " ") or norm == phrase:
            return True
    verb, obj = option_key(text)
    if verb in _GENERIC_VERBS and obj in _GENERIC_OBJECTS:
        return True
    if obj in _GENERIC_OBJECTS and verb in {"try", "go", "walk"}:
        return True
    return False


def narrate_choice(idea: str) -> str:
    """Say what the Queen did without repeating the option's capital verb."""
    text = clean_whitespace(idea).strip(" .")
    if not text:
        return "The Queen chose a kinder path."
    phrase = text[0].lower() + text[1:]
    return f"The Queen chose to {phrase}."


def first_person(idea: str) -> str:
    text = clean_whitespace(idea).strip(" .")
    if not text:
        return "take the kinder path"
    return text[0].lower() + text[1:]


def _scene_rank(text: str, phase: str) -> int:
    lowered = text.casefold()
    if phase == "closing":
        hints = ("nugget", "crown", "vault", "golden", "throne", "home")
    elif phase == "rising":
        hints = ("trail", "glitter", "woods", "crystal", "fox", "dew", "fern")
    else:
        hints = ("gnome", "cake", "bakery", "kitchen", "jam", "tart", "tea", "pie")
    return 0 if any(hint in lowered for hint in hints) else 1


def choose_poll_options(
    offered: list[str] | tuple[str, ...],
    phase: str = "ongoing",
    count: int = 3,
) -> tuple[str, ...]:
    """Pick fresh, concrete options that do not repeat this story."""
    used_text = {normalize_option(item) for item in offered}
    used_keys = {option_key(item) for item in offered}
    used_keys.discard(("", ""))
    chosen: list[str] = []
    local_text: set[str] = set()
    local_keys: set[tuple[str, str]] = set()
    ranked = sorted(enumerate(_POOL), key=lambda item: (_scene_rank(item[1], phase), item[0]))
    for _index, label in ranked:
        if is_banned_option(label):
            continue
        norm = normalize_option(label)
        key = option_key(label)
        if not key[0] or not key[1]:
            continue
        if norm in used_text or norm in local_text:
            continue
        if key in used_keys or key in local_keys:
            continue
        chosen.append(label)
        local_text.add(norm)
        local_keys.add(key)
        if len(chosen) == count:
            return tuple(chosen)
    raise ConfigError(
        "Not enough fresh poll options remain for this chapter. "
        "Every choice must be a new, concrete action."
    )
