"""
Fetch a fixed list of Don't Starve Together pages from dontstarve.wiki.gg,
clean them to plain text, and save one .txt file per page.

Run from src/:
    pip install beautifulsoup4
    python dst_corpus/fetch_dst_wiki.py             # rebuild docs/ from the raw cache; only pages not cached yet are fetched
    python dst_corpus/fetch_dst_wiki.py --refresh   # re-fetch every page at its latest revision, then rebuild

Output (in ./dst_corpus/):
    raw/<slug>.json     the API's response for each title in PAGES, exactly as fetched (not committed:
                        ~400 KB per page, and rebuildable). Changing the cleaning code only needs a
                        rebuild from here, so the wiki isn't called again and the input stays fixed.
    docs/<slug>.txt     one cleaned page per file: title first, then paragraphs separated by
                        blank lines; section headings are their own "## Heading" lines.
                        Named after the page without its /DST suffix: Battle_Helm.txt, Guides-Taming_a_Beefalo.txt
    manifest.json       title, which wiki page was used, URL, revision ID, fetch time
    ATTRIBUTION.md      license credit for the wiki text (CC BY-SA 4.0)
    missing.txt         page titles the wiki didn't have (fix these in PAGES and re-run)

Rules:
- For each title, try "<Title>/DST" first (wiki.gg keeps DST-specific versions there),
  then "<Title>/Don't Starve Together", then "<Title>". The manifest records which one was used.
- Inside a page, tabs (tabbers and infobox tabs) keep only the DST tab when there is one;
  otherwise every tab is kept with its label, e.g. "[Reign of Giants]".
- Drops sections that are noise for Q&A: quotes, gallery, trivia, bugs, references, etc.,
  plus character examine quotes ("...", –Wilson) wherever they appear.
- Turns every table row into one line, so stats in infoboxes and tables survive.
- Pinned by revision ID: a plain run reuses the cached revisions; --refresh fetches the latest ones.
"""

import argparse
import json
from collections import Counter
import re
import ssl
import time
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

from bs4 import BeautifulSoup, Comment, NavigableString, Tag

try:
    import certifi  # python.org's Python on macOS doesn't use the system certificates
    SSL_CONTEXT = ssl.create_default_context(cafile=certifi.where())
except ImportError:
    SSL_CONTEXT = ssl.create_default_context()

API = "https://dontstarve.wiki.gg/api.php"
WIKI = "https://dontstarve.wiki.gg/wiki/"
OUT = Path("./dst_corpus")
RAW = OUT / "raw"
DST_SUFFIXES = ("/DST", "/Don't Starve Together")  # wiki.gg's DST-specific versions of a page
BOILERPLATE_MIN_PAGES = 3
DELAY_SECONDS = 1.5  # be polite to the wiki
USER_AGENT = "dst-rag-portfolio/0.1 (personal learning project; one-off fetch)"

# Built from the question sheet's "Wiki pages needed" column.
# Wortox is left out on purpose: it's the "known to the model, missing from the corpus" decline test.
PAGES = [
    # Sanity
    "Sanity", "Night", "Day-Night Cycle", "Shadow Creatures", "Nightmare Fuel",
    # Food & cooking
    "Food", "Crock Pot", "Dishes", "Food Value", "Spoilage", "Ice Box", "Tent",
    "Meat", "Cooked Meat", "Meatballs", "Meaty Stew", "Pierogi", "Taffy", "Powdercake",
    # Seasons & temperature
    "Seasons", "Winter", "Freezing", "Overheating", "Thermal Stone", "Puffy Vest", "Beefalo Hat",
    # Beefalo
    "Beefalo", "Beefalo Treats", "Forget-Me-Lots", "Birchnut",
    # Characters
    "Characters", "Wigfrid", "Wilson", "Wendy", "Willow", "Wolfgang", "Wickerbottom",
    # Bosses & mobs
    "Deerclops", "Bearger", "Antlion", "Moose/Goose", "Bee Queen", "Celestial Champion",
    "Lunar Island", "Spider", "Spider Queen", "Spider Den", "Tentacle", "Tallbird",
    # Gear
    "Battle Spear", "Battle Helm", "Ham Bat", "Spear", "Gold Nugget", "Pig King", "Pig",
    "Pig House", "Sewing Kit",
    # Guides (for open-ended questions). Only Getting Started is kept: Taming a Beefalo repeats the Beefalo page
    # with wrong numbers, and Combatting Bosses is single-player strategy that fails in DST.
    "Guides/Getting Started Guide",
]

DROP_SECTIONS = {
    "quotes", "gallery", "trivia", "bugs", "references", "see also", "mentions",
    "blueprint", "blueprints", "external links", "notes and references", "skins",
    "sounds",  # only captions of audio clips: "Bearger sounds: Bearger Chew."
    "assets",  # galleries of the game's art files
    "reference",  # an empty heading on some pages
}
# Hand edits for one page, decided page by page. Each "old" text must be found, or the build stops,
# so a wiki edit that changes the text gets noticed.
PAGE_EDITS = {
    "Ham Bat": [("Insulated Pack, Sea Sack, Chef Pouch", "Insulated Pack, Chef Pouch")],  # Sea Sack is Shipwrecked-only
    "Thermal Stone": [  # the stage column is only the stone's icon
        *[(f"Stage: Thermal Stone Stage {n};", f"Stage: {n};") for n in (1, 2, 4, 5)],
        ("Stage: Thermal Stone;", "Stage: 3;"),
    ],
    "Spider Queen": [
        # Single-player Don't Starve behaviour; the DST numbers are in the "every 10 seconds" paragraph.
        ("After spawning, she will give birth to Spiders every 20 seconds, and if the queen has a combat target, "
         "a third of these will be Spider Warriors. ", ""),
        # "twice as fast" compared with Don't Starve, whose numbers are removed above
        ("The Spider Queen will give birth to Spiders twice as fast, doing so every 10 seconds.",
         "After spawning, the Spider Queen will give birth to Spiders every 10 seconds."),
    ],
    "Meat": [("Meat\nRestores: 25 Hunger, 20 Health", "Jerky\nRestores: 25 Hunger, 20 Health")],  # Jerky's infobox
    "Food Value": [("a dish like Monster Meat Meat Meat Berries,", "a dish like Monster Meat, Meat, Meat and Berries,")],
    "Spider Den": [
        # these infobox stats are for Webber sleeping in a Tier 3 Den, as the page says
        *[(f"{stat}: {value} (Webber only)", f"{stat} while sleeping in a Tier 3 Den: {value} (Webber only)")
          for stat, value in [("Health restored", "+1.5/second"), ("Hunger change", "-1.5/second"),
                              ("Sanity restored", "+1/second")]],
        # the wiki marks this as single-player Don't Starve only
        (" Although the nest cannot be attacked like the Spider Den or Spilagmite, it can be destroyed by burning "
         "an item in the middle of the webbing (Don't Starve icon only.) This will remove the sticky webbing soon after.",
         ""),
    ],
    "Birchnut": [
        ("- Roasted Birchnut: crafted from Birchnut", "- Roasted Birchnut: cooked on a fire from Birchnut"),
        # players can't eat raw Birchnuts; the stats are there for the mobs that do
        ("Restores: 9.375 Hunger, 1 Health, 0 Sanity\nCan be planted.",  # raw only; Roasted's next line differs
         "Restores (only when eaten by mobs such as Pigs, Bunnymen and Gobblers; players can't eat raw "
         "Birchnuts): 9.375 Hunger, 1 Health, 0 Sanity\nCan be planted."),
    ],
    "Forget-Me-Lots": [  # the three counts depend on Pearl's Decoration Score
        ("with Dried Forget-Me-Lots ×6 / 4 / 2, Empty Bottle",
         "with Dried Forget-Me-Lots ×6 (×4 once Pearl's Decoration Score is above 50, ×2 above 75), Empty Bottle "
         "(given back after all 10 uses of the tea)"),
    ],
    "Beefalo": [
        ("Drops: Drop: Meat ×4", "Drops: Meat ×4"),
        ("(Teen); Manure Periodic", "(Teen); Periodic: Manure"),
        ("Sleep Darts to put it to sleep: 1 (Baby) 2 (Toddler, Teen)", "Sleep Darts to put it to sleep: 1 (Baby), 2 (Toddler, Teen)"),
        # the hits table's second column is the Baby Beefalo (its numbers fit 300 health)
        ("Beefalo (2)", "Baby Beefalo"),
        # this tendency row lost its column names (merged cells)
        ("Tendency: PudgyDomesticatedBeefalo Pudgy;", "Tendency: Pudgy;"),
        ("(about +0.125 per day of continuous feeding) +0.02 per overfeeding",
         "(about +0.125 per day of continuous feeding), +0.02 per overfeeding"),
    ],
    "Dishes": [
        ("Recipe Notes: No Meats Can replace Butterfly Wings", "Recipe Notes: No Meats. Can replace Butterfly Wings"),
        ("Recipe Notes: No Meats Max Inedible ×2.0. Max Monster Foods ×1.0.",
         "Recipe Notes: No Meats; max Inedible ×2.0, max Monster Foods ×1.0"),
        ("Recipe Notes: No Inedible Max Meats ×1.5", "Recipe Notes: No Inedible; max Meats ×1.5"),
        ("Recipe Notes: No Inedible Max Monster Foods ×1.0", "Recipe Notes: No Inedible; max Monster Foods ×1.0"),
        ("Recipe Notes: No Inedible, Max Meats ×0.75", "Recipe Notes: No Inedible; max Meats ×0.75"),
        ("(Corn or Popperfish, Corn Cod, Don't Starve Together icon) + Honey", "(Corn, Popperfish or Corn Cod) + Honey"),
        ("(Berry / All Juicy Berries, Don't Starve Together icon)", "(Berries or Juicy Berries)"),
        ("(Berries / All Juicy Berries)", "(Berries or Juicy Berries)"),
        ("(Lichen or Kelp Frond, Don't Starve Together)", "(Lichen or Kelp Frond)"),
        ("Meats >0, + (Vegetables or Fruits)×0.5", "Meats >0 + (Vegetables or Fruits) ×0.5"),
        ("a dish that uses Fish Frog Legs Corn Twigs as", "a dish that uses Fish, Frog Legs, Corn and Twigs as"),
    ],
    "Wolfgang": [("Recipe: Boards × 4, Cut Stone × 2, Rope × 3, Science Machine;",
                  "Recipe: Boards × 4, Cut Stone × 2, Rope × 3 (at a Science Machine);")],
    "Wendy": [
        ("a health pool of 150 Abigail's health.", "a health pool of 150."),
        ("×3, (need Ghastly Experience (Skill))", "×3 (needs the Ghastly Experience skill)"),
        ("×3, (need Shadow Sisterhood II)", "×3 (needs the Shadow Sisterhood II skill)"),
        ("×3, (need Lunar Sisterhood II)", "×3 (needs the Lunar Sisterhood II skill)"),
    ],
    "Wigfrid": [
        ("upgraded. *With the Elding Spear Enhancement I,", "upgraded. With the Elding Spear Enhancement I,"),
        ("enemies. Elding Spear Restrained Static Hand Charged Elding Spear",
         "enemies. Elding Spear + Restrained Static → Charged Elding Spear."),
        ("Wigfrid also gains Inspiration when receiving damage from mobs",
         "Wigfrid also gains Inspiration when receiving damage from mobs."),
    ],
    "Willow": [
        ("up to +11/min per nearby link = Fire", "up to +11/min per nearby fire"),  # broken wiki link markup
        # the wiki's unit is wrong: -1.833/s = Sanity's -100/min freezing drain x Willow's 1.1 modifier (user-confirmed)
        ("-1.833 Sanity /min (the drain accounts for Willow's Sanity modifier)",
         "-1.833 Sanity /s, about -110 Sanity /min (the drain accounts for Willow's Sanity modifier)"),
    ],
    "Wickerbottom": [
        ("due to her being an insomniac means restore structures like", "due to her being an insomniac, so sleeping structures like"),
        ("The maximum amount of bees commanded at once is 18.", "The maximum amount of bees commanded at once is 16."),  # the user confirmed 16
    ],
    "Overheating": [
        ("Overheating is a game mechanic introduced in the Reign of Giants DLC, as well as appearing in the "
         "Shipwrecked and Hamlet DLCs, as well as Don't Starve Together.", "Overheating is a game mechanic in Don't Starve Together."),
        ("Overheating happens during Summer or Dry Season.", "Overheating happens during Summer."),  # Dry Season: Shipwrecked
        ("Surviving Summer or Dry Season will depend", "Surviving Summer will depend"),
        ("Cool Source: Moon Caller's Staff Polar Light;", "Cool Source: Polar Light (from the Moon Caller's Staff);"),
        (" In the Shipwrecked DLC, there is no risk in doing so in Dry Season, as the temperature is not as severe "
         "compared to Summer. In the Hamlet DLC, the effect of being indoor is the same as that of staying under a tree.", ""),
        ("Item: Wormwood Blooming Wormwood;", "Item: Wormwood (Blooming);"),
        ("In the Hamlet DLC / Don't Starve Together, the canopy in Deep Rainforest and Gas Rainforest biomes / "
         "Waterlogged biome will provide shelter", "In Don't Starve Together, the canopy in the Waterlogged biome will provide shelter"),
    ],
    "Freezing": [
        ("during heavy rainfall in Spring, in the Reign of Giants DLC.", "during heavy rainfall in Spring."),
        ("When any DLC is active, certain food items will temporarily warm the player.",
         "Certain food items will temporarily warm the player."),
        ("Food: Chili Flakes Any dishes with Chili Flakes;", "Food: Chili Flakes (and any dish with Chili Flakes);"),
        ("ranges from -20° to 40° (90° in DLCs and DST).", "ranges from -20° to 90°."),
        ("Duration: 15 seconds; 45 seconds in Don't Starve Together", "Duration: 45 seconds"),
        ("Duration: variable, (affected by rain, except for Chiminea)", "Duration: variable (affected by rain)"),
        ("Duration: 2 minutes, 3.5 days in Don't Starve Together", "Duration: 3.5 days"),
        ("Heat Source: Fire Willow (Willow only);", "Heat Source: Being on fire as Willow;"),  # the icon is Willow burning
    ],
    "Sewing Kit": [("Name: Bernie Willow;", "Name: Bernie (Willow's);")],  # Willow's portrait after the name
    "Celestial Champion": [  # the weapons table is split in two; its heading repeats before the second half
        ("Hits to kill with each weapon, for Celestial Champion Phase 1, Celestial Champion Phase 2 and Celestial "
         "Champion Phase 3 (default damage; a character's own weapon uses that character's damage):\n- Strident Trident",
         "- Strident Trident"),
    ],
    "Guides/Getting Started Guide": [
        ("Don't Starve is a game with simple mechanics.", "Don't Starve Together is a game with simple mechanics."),
        ("The picture below is a labeled game screen with HUD, short for Heads-Up-Display. (note: Sanity/Hunger "
         "wrong way around)", "The game screen has a HUD, short for Heads-Up-Display:"),  # the picture isn't kept
        ("DLCs and DST introduce the Wetness mechanic,", "Don't Starve Together has a Wetness mechanic,"),
        ("Summer and Winter are the two seasons in Don't Starve (there are four in the Reign of Giants DLC as well "
         "as DST; Autumn and Spring).", "Don't Starve Together has four seasons: Autumn, Winter, Spring and Summer."),
        ("In Reign of Giants, however, many things can happen on a full moon,", "However, many things can happen on a full moon,"),
        (" This can be done on the Pocket Edition version of Don't Starve by pressing the pause button on the bottom "
         "right-hand corner.", ""),
        # single-player's crafting tabs (Refine, Fight, Magic...); DST's crafting menu is organised differently
        (" in the Icon Tools tab", ""), (" in the Icon Light tab", ""), (" in the Icon Science tab", ""),
        (" in the Icon Refine tab", ""), (" in the Icon Fight tab", ""), (" in the Icon Food tab", ""),
        (" in the Icon Magic tab", ""),
        ("The spoilage rate will double if the food is left on the ground,",  # Food page: x1.5 on the ground
         "The spoilage rate will increase by 50% if the food is left on the ground,"),
        ("Summer & Winter:", "Seasons:"),
        ("Summer does not have much of a change from the game's normal state besides the change in Day times. "
         "Winter, however, is drastically different.", "Winter is drastically different from the other seasons."),
        # Basic Farms can't be crafted in DST; farming uses tilled Farm Soil
        (", and Manure to open up Farming.", "."),
        ("because lots of Manure can be found and they are important to build Farms, as well as being usable for "
         "fertilizing crops.", "because lots of Manure can be found, which is useful for fertilizing crops."),
        ("- Building Farms for planting Seeds.", "- Tilling Farm Soil (with a Garden Hoe or Garden Digamajig) to plant Seeds."),
        # Meat Effigy/DST: costs 40 Health, doesn't lower maximum health, and a ghost activates it
        ("(but players will lose 30 from their maximum Health for each Meat Effigy built):",
         "(crafting it costs 40 Health, but doesn't lower maximum health):"),
        ("However, the Meat Effigy will automatically resurrect the player on death when created.",
         "A Meat Effigy doesn't resurrect the player automatically: after death, the player's ghost uses the "
         "\"Activate Meat Effigy\" button."),
    ],
    "Characters": [
        ("a more unique gameplay experience. And unlocked from the start.",
         "a more unique gameplay experience, and are unlocked from the start."),
        ("#### Woby", "### Woby"), ("#### Curio Collector", "### Curio Collector"), ("#### Pugna", "### Pugna"),
        ("#### The Gorge NPCs", "### The Gorge NPCs"), ("#### Crabby Hermit", "### Crabby Hermit"),  # not under Abigail
        ("Practices Balloonomancy..", "Practices Balloonomancy."),
        ("These characters were exclusive to The Gorge event. Include the goat mother",
         "These characters were exclusive to The Gorge event. They include the goat mother"),
    ],
    "Food": [
        ("There are two ways to categorize Food:",  # the two ways were "See also" notes
         "There are two ways to categorize Food: by Food Value, used in Crock Pot recipes, and by Food Type."),
        ("Condition: Wet state Wetness Meter;", "Condition: Wet;"),
        ("Condition: Melting near Heat Source Fire Pit;", "Condition: Melting near a heat source such as a Fire Pit;"),
        ("during Winter's Feast These foods", "during Winter's Feast. These foods"),
        ("In Don't Starve Together icon Don't Starve Together, characters gain", "In Don't Starve Together, characters gain"),
        ("Favorite Food: Pomegranate, Sliced Pomegranate Pomegranates", "Favorite Food: Pomegranate, Sliced Pomegranate"),
        ("Favorite Food: Cooked Cave Banana Cooked Banana", "Favorite Food: Cooked Banana"),
        ("Favorite Food: Durian, Extra Smelly Durian Durians", "Favorite Food: Durian, Extra Smelly Durian"),
    ],
    "Day-Night Cycle": [
        ("Gobblers, Pigs/Bores, Ballphins, Rabbits,", "Gobblers, Pigs, Rabbits,"),  # Wildbores, Ballphins: Shipwrecked
        # season icons from single-player's two seasons: "Summer" means any season but Winter
        ("Mob: Butterfly Summer;", "Mob: Butterfly (outside Winter);"), ("Mob: Butterfly Winter;", "Mob: Butterfly (Winter);"),
        ("Mob: Bee Summer;", "Mob: Bee (outside Winter);"), ("Mob: Bee Winter;", "Mob: Bee (Winter);"),
        ("Mob: Mosquito Summer;", "Mob: Mosquito (outside Winter);"), ("Mob: Mosquito Winter;", "Mob: Mosquito (Winter);"),
        ("Mob: Frog Summer;", "Mob: Frog (outside Winter);"), ("Mob: Frog Winter;", "Mob: Frog (Winter);"),
        ("Mob: Crow, Redbird Summer Only Snowbird Winter Only;", "Mob: Crow, Redbird (outside Winter), Snowbird (Winter only);"),
        ("Mob: Rabbit, Rabbit Winter Only;", "Mob: Rabbit;"),  # the second icon is the winter-coat Rabbit
        ("Mob: Pengull Winter Only;", "Mob: Pengull (Winter only);"),
        ("Mob: Hound, Blue Hound Winter Only Red Hound Summer Only;",
         "Mob: Hound, Blue Hound (Winter only), Red Hound (outside Winter);"),
        ("Mob: MacTusk, WeeTusk Winter Only;", "Mob: MacTusk, WeeTusk (Winter only);"),
        ("Mob: Treeguard Summer;", "Mob: Treeguard (outside Winter);"),
        ("Mob: Spider Queen Summer;", "Mob: Spider Queen (outside Winter);"),
        # Don't Starve's two-season year (20 Summer + 16 Winter days, chart not kept) -> what holds in DST,
        # taken from the page's Reign of Giants paragraph
        ("Note: This section relates to Sandbox/Survival mode only.", ""),
        ("The amount of daylight varies throughout the game. In mid- Summer (starting around Day 3) the Day phase is "
         "more than half of the total clock, while Night lasts only 2 segments. In Winter, Night is about 1/3 of the "
         "clock and Dusk nearly half. One complete cycle of the seasons lasts 36 days; 20 Summer and 16 Winter. Below "
         "is a chart showing the amount of each phase throughout the seasons:",
         "The number of segments per phase changes depending on the season. During the full moon, the moon gives "
         "enough light to walk around."),
        # single-player caves: own cycle, no temperature
        ("Caves have a unique Day-Night Cycle. Time doesn't pass the same as it does on the surface, but there's "
         "still a Day-Night cycle. The only way", "The only way"),
        (" Naturally, Seasons do not impact caves with day length (as there is no day) or temperature. Players who "
         "are freezing from the cold warm up as soon as they go underground.", ""),
    ],
    "Winter": [
        ("In Don't Starve, Reign of Giants and Don't Starve: Together, Winter is one of the available seasons. "
         "By default, Winter lasts for 16 (15) days.",  # the 15 carried a DST icon
         "In Don't Starve Together, Winter is one of the four seasons. By default, Winter lasts for 15 days."),
        ("In Don't Starve, it begins directly from Summer and continues into another Summer. In Reign of Giants "
         "and Don't Starve: Together, it is one of the four available seasons. It is preceded", "It is preceded"),
        ("during Summer (Don't Starve only) /Autumn.", "during Autumn."),
        ("(this snow melts away during Summer or Winter rain)", "(this snow melts away in Spring or during Winter rain)"),
        ("Snow will all melt away when it turns to Summer, or if", "Snow will all melt away when it turns to Spring, or if"),
        ("on the last day of Summer (or Autumn in the Reign of Giants DLC) so", "on the last day of Autumn so"),
        ("## Reign of Giants", "## Other Changes"),
        ("In the Reign of Giants DLC, Mini Glaciers will form during Winter", "Mini Glaciers will form during Winter"),
        ("In addition to this, Night and Dusk are even longer during Winter in the DLC,",
         "In addition to this, Night and Dusk are longer during Winter,"),
        ("The DLC adds some new insulating items, like the Hibearnation Vest, to help fend off the cold.",
         "Insulating items like the Hibearnation Vest help fend off the cold."),
        ("In the Reign of Giants DLC, there is a version of this set piece", "There is also a version of this set piece"),
    ],
    "Sanity": [
        ("Sanity is the Character's \"mental health\" in Don't Starve.",
         "Sanity is the Character's \"mental health\" in Don't Starve Together."),
        ("When inactive survivors begin shaking with their head in their hands.",
         "When inactive, survivors begin shaking with their head in their hands."),
        ("- Shadow Watchers appears.", "- Shadow Watchers appear."),
    ],
    "Tentacle": [(" During Adventure Mode, the sanity meter indication can be a lifesaver if the player is "
                  "traveling in a swamp at dusk or night.", "")],  # Adventure Mode is single-player only
    "Shadow Creature": [
        ("a type of Monster in Don't Starve.", "a type of Monster in Don't Starve Together."),
        ("at which point they despawn by turning into Nightmare Fuel (Don't Starve) or disappearing without "
         "any drops (DLCs and Don't Starve Together).", "at which point they despawn without any drops."),
        ("Terrorclaw, Swimming Horror, Parasitic Shadeling", "Terrorclaw, Parasitic Shadeling"),  # Shipwrecked
        ("Mr. Skitts, Mr. Skittish, Wavey Jones", "Mr. Skitts, Wavey Jones"),  # not in DST
    ],
    "Spider": [
        # The "Hand" row is a Spider's loot (one of three items) when it is killed.
        ("- Monster Meat: made by hand from Spider (or Silk or Spider Gland)",
         "- Monster Meat, Silk or Spider Gland: dropped when a Spider is killed, either on the ground "
         "or by murdering one held in the inventory"),
        # The "Hand" rows are a Switcherdoodle given to a Spider, which turns it into another kind.
        *[(f"- {kind}: made by hand from Spider, {doodle} Switcherdoodle",
           f"- {kind}: made by feeding a {doodle} Switcherdoodle to a Spider "
           f"(only Webber can craft Switcherdoodles; any player can feed one)")
          for kind, doodle in [("Spider Warrior", "Warrior"), ("Dangling Depth Dweller", "Dangler"),
                               ("Cave Spider", "Cave"), ("Spitter", "Spitter"), ("Shattered Spider", "Shatter"),
                               ("Nurse Spider", "Nurse"), ("Sea Strider", "Strider")]],
    ],
}
# Whole lines to drop from one page, by how they start (e.g. a tip that only applies to another game).
PAGE_DROP_LINES = {
    "Spider Queen": ["- When playing as Webber in the Hamlet DLC"],
    "Pig": ["Possible Pig names:", "Aemilian; Alex; Alia"],  # ~150 random names; the sentence about them stays
    "Dishes": ["Visual Reminder:", "Reign of Giants Shipwrecked Hamlet Don't Starve Together"],  # the table's icon legend
    "Gold Nugget": ["- Compass: crafted at a Science Machine from Gold Nugget, Papyrus"],  # not the DST recipe
    "Spider Den": ["While too many Spider Dens on a map may become problematic"],  # about DS, Shipwrecked, Hamlet
    # Downloadable Content section: its Reign of Giants facts moved into Seasons; Shipwrecked/Hamlet dropped
    "Guides/Getting Started Guide": [
        "If players have any inquiry, please feel free",  # wiki talk-page note
        "Pause:", "Used to stop the game and choose an option",  # single-player: DST keeps running in multiplayer
    ],
    "Characters": ["## Character Mods", "On the PC version of Don't Starve, Characters created by users"],  # single-player modding
    "Day-Night Cycle": ["## Downloadable Content", "In the Reign of Giants DLC, The number of segments",
                        "In the Shipwrecked DLC, the number of segments", "In the Hamlet DLC, when being in any interior"],
    "Sanity": [
        "Sanity ≤ 80%", "- Mr. Skitts will appear.",  # Mr. Skitts is Shipwrecked/Hamlet only
        "- Willow begins lighting fires. (Don't Starve)",
    ],
}

REMOVE_SELECTORS = [
    "script", "style", "sup.reference", "span.mw-editsection", ".mw-editsection",
    "#toc", ".toc", ".navbox", "table.navbox", ".ranger-navbox", ".thumb", "figure", ".gallery",
    "ul.gallery", ".mw-references-wrap", "ol.references", ".noprint", ".mw-empty-elt",
    ".audio", "audio",
]


def slug(title: str) -> str:
    """Stable, filesystem-safe name. The /DST suffix is dropped (every page is DST) and any other
    '/' becomes '-': 'Battle Helm/DST' -> 'Battle_Helm', 'Guides/Getting Started Guide' -> 'Guides-Getting_Started_Guide'."""
    for suffix in DST_SUFFIXES:
        title = title.removesuffix(suffix)
    s = title.replace("/", "-").replace(" ", "_")
    return re.sub(r"[^A-Za-z0-9_\-]", "", s)


def clean_text(s: str) -> str:
    """Collapse whitespace, and drop the space that icon/link replacement leaves before punctuation:
    'Cut Stone , 6 Charcoal .' -> 'Cut Stone, 6 Charcoal.', "Food 's" -> "Food's", '( Wanda )' -> '(Wanda)'."""
    s = re.sub(r"\s+", " ", s).strip()
    s = re.sub(r" ([,.;:!?)])", r"\1", s)
    s = re.sub(r"\( ", "(", s)
    s = re.sub(r"([a-z]{2})\.([A-Z])", r"\1. \2", s)  # missing space in the wiki: "Chest.It drops" (not "Mr.P")
    s = re.sub(r"([a-z]{2})\(([A-Z0-9])", r"\1 (\2", s)  # "creatures(Pigs" -> "creatures (Pigs"
    s = re.sub(r'" ([A-Z][^"]*?) "', r'"\1"', s)  # a quoted link: 'the " Transmute Icky I " skill'
    s = re.sub(r"s ' ", "s' ", s)  # plural possessive: "Jellybeans ' health" -> "Jellybeans' health"
    return re.sub(r" 's\b", "'s", s)


def api_parse(page: str) -> dict | None:
    """Return the API's 'parse' object, or None if the page doesn't exist."""
    params = {
        "action": "parse", "page": page, "prop": "text|revid|displaytitle",
        "redirects": "1", "disablelimitreport": "1", "format": "json", "formatversion": "2", "maxlag": "5",
    }
    url = API + "?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=30, context=SSL_CONTEXT) as resp:
        data = json.load(resp)
    time.sleep(DELAY_SECONDS)
    if "error" in data:
        if data["error"].get("code") == "missingtitle":
            return None
        raise RuntimeError(f"{page}: {data['error']}")
    return data["parse"]


# ---------- HTML -> text ----------

HEADING_LINE = re.compile(r"^(#{2,6}) (.+)$")


def is_heading(p: str) -> bool:
    return "\n" not in p and HEADING_LINE.match(p) is not None


def heading_level(p: str) -> int:
    return len(HEADING_LINE.match(p).group(1))


def heading_info(el: Tag) -> tuple[int, str] | None:
    """Return (level, text) if el is a heading (h2-h4, or MediaWiki's div.mw-heading wrapper)."""
    if el.name in ("h2", "h3", "h4"):
        return int(el.name[1]), clean_text(el.get_text(" "))
    if el.name == "div" and "mw-heading" in (el.get("class") or []):
        h = el.find(["h2", "h3", "h4"])
        if h:
            return int(h.name[1]), clean_text(h.get_text(" "))
    return None


TABLE_ROWS_PER_CHUNK = 20
TABLE_CHARS_PER_CHUNK = 3000  # ~750 tokens


def hidden(tag: Tag) -> bool:
    return "display:none" in (tag.get("style") or "").replace(" ", "")


def hits_cell_text(td: Tag) -> str:
    """A hits-table cell with each icon as ⟨name⟩ and each line break as ' ¦ '."""
    td = BeautifulSoup(str(td), "html.parser")
    for img in td.find_all("img"):
        name = re.sub(r"\.(png|gif|jpe?g|webp)$", "", img.get("alt") or "", flags=re.I).removesuffix(" Portrait")
        img.replace_with(f" ⟨{name}⟩ ")
    for note in td.select("span.help"):
        note.decompose()  # tooltip notes are read by hits_note()
    for br in td.find_all("br"):
        br.replace_with(" ¦ ")
    return clean_text(td.get_text(" "))


def hits_note(td: Tag) -> str:
    """A weapon's hover note, minus sentences about the wiki's own table controls."""
    texts = [clean_text(n.get("title") or "") for n in td.select("span.help")]
    sentences = [x for t in texts for x in re.split(r"(?<=\.) ", t) if x and "Advanced Options" not in x]
    return " ".join(sentences)


def hits_value(td: Tag) -> str:
    """'200 (142 ⟨Wettargetdamage⟩)' -> '200 (142 if the target is wet)', '211 (169 ⟨Void Cowl⟩)' ->
    '211 (169 with Void Cowl)', '158 (Old) <br> 230 (Middle age)' -> '158 (Old), 230 (Middle age)'."""
    text = hits_cell_text(td)
    text = re.sub(r"\(\s*⟨Wettargetdamage⟩\s*\)", "", text)
    text = re.sub(r"\(\s*([\d.]+(?:\s*-\s*[\d.]+)?)\s*⟨([^⟩]+)⟩\s*\)",
                  lambda m: f"({m[1]} {'if the target is wet' if m[2] == 'Wettargetdamage' else 'with ' + m[2]})", text)
    text = re.sub(r"\s*¦\s*\(", " (", text)
    text = re.sub(r"\s*¦\s*", ", ", text)
    return clean_text(text.replace("⟨", "").replace("⟩", ""))


def hits_weapon(td: Tag) -> str:
    """'⟨Dark Sword⟩ ⟨Glass Cutter⟩' -> 'Dark Sword, Glass Cutter'; '⟨Alarming Clock⟩ ( ⟨Wanda⟩ )' -> 'Alarming Clock (Wanda)'."""
    text = hits_cell_text(td).replace("¦", " ")
    text = re.sub(r"\(\s*⟨([^⟩]+)⟩\s*\)", r"(\1)", text)
    text = re.sub(r"⟩\s*⟨", ", ", text)
    return clean_text(text.replace("⟨", "").replace("⟩", ""))


def hits_to_kill_lines(table: Tag) -> list[str]:
    """The interactive 'hits to kill with each weapon' table, at the default 1x damage (the visible column;
    other damage modifiers are hidden columns). A character's own weapon is shown with that character's damage.
    Returns a header line, then one line per weapon: '- Dark Sword, Glass Cutter: 331'."""
    rows = table.find_all("tr")
    head = next((tr for tr in rows if tr.find("th") and clean_text(tr.find("th").get_text(" ")) == "Weapon"), None)
    if head is None:
        return []
    cols = []
    for th in head.find_all("th")[1:]:
        if hidden(th):
            continue
        img = th.find("img")
        name = re.sub(r"\.(png|gif|jpe?g|webp)$", "", img.get("alt") or "", flags=re.I) if img else clean_text(th.get_text(" "))
        cols.append(name if name not in cols else f"{name} ({sum(c.startswith(name) for c in cols) + 1})")
    # "Celestial Champion Phase 1/2/3" -> rows say "Phase 1/2/3"
    words = [c.split() for c in cols]
    common = 0
    while len(cols) > 1 and all(len(w) > common + 1 and w[common] == words[0][common] for w in words):
        common += 1
    if common and all(len(w) == common + 1 and w[-1].isdigit() for w in words):
        common -= 1  # keep "Phase 1", not just "1"
    labels = [" ".join(w[common:]) for w in words]
    if len(cols) == 1:
        header = f"Hits to kill a {cols[0]} with each weapon (default damage; a character's own weapon uses that character's damage):"
    else:
        header = f"Hits to kill with each weapon, for {join_and(cols)} (default damage; a character's own weapon uses that character's damage):"
    lines = [header]
    for tr in rows:
        tds = tr.find_all("td", recursive=False)
        if not tds:
            continue
        values = [hits_value(td) for td in tds[1:] if not hidden(td)]
        weapon = hits_weapon(tds[0])
        if not weapon or len(values) != len(cols):
            continue
        if len(cols) == 1:
            line = f"- {weapon}: {values[0]}"
        else:
            line = f"- {weapon}: " + "; ".join(f"{l}: {v}" for l, v in zip(labels, values))
        note = hits_note(tds[0])
        lines.append(f"{line} (note: {note.rstrip('.')})" if note else line)
    return lines


def is_hits_to_kill_table(table: Tag) -> bool:
    """The 'how many hits does each weapon need' tables: rows of bare numbers, useless as text."""
    for tr in table.find_all("tr"):
        first = tr.find(["th", "td"])
        if first is not None and clean_text(first.get_text(" ")).lower() in ("weapon", "weapons"):
            return True
    return False


def dedupe_repeat(s: str) -> str:
    """'Twigs Twigs' -> 'Twigs' (an icon's name followed by the same name as text)."""
    return re.sub(r"\b([A-Z][\w'\-]*(?: [\w'\-]+){0,3}) \1\b", r"\1", s)


def dedupe_list(text: str) -> str:
    """Drop an item that repeats the one before it: several icons with one name (the Shadow Pieces,
    Thermal Stone states) -> 'Shadow Pieces, Shadow Pieces' -> 'Shadow Pieces'."""
    items = text.split(", ")
    return ", ".join(x for i, x in enumerate(items) if i == 0 or x.rstrip(",") != items[i - 1].rstrip(","))


def tribute_lines(table: Tag) -> list[str] | None:
    """Antlion's Delay / Items / Exchange table as sentences (agreed on Antlion):
    '- Rocks, Egg, …: each delays the next disturbance by 160 seconds, and the Antlion gives back a Desert Stone.'
    None for any other table."""
    rows = table.find_all("tr")
    if not rows or [clean_text(c.get_text(" ")) for c in rows[0].find_all(["th", "td"])] != ["Delay", "Items", "Exchange"]:
        return None
    lines = []
    for tr in rows[1:]:
        cells = [dedupe_list(clean_text(c.get_text(" "))).rstrip(",") for c in tr.find_all(["th", "td"])]
        if len(cells) != 3 or not cells[1]:
            continue
        delay, items, exchange = cells
        gifts = [g.strip() for g in exchange.split(",") if g.strip()]
        if not gifts:
            back = "gives nothing back"
        elif all(g.startswith("Blueprint for ") for g in gifts):
            things = join_and([g.removeprefix("Blueprint for ") for g in gifts])
            back = f"gives back {'Blueprints' if len(gifts) > 1 else 'a Blueprint'} for {things}"
        else:
            back = "gives back " + join_and([f"a {g}" for g in gifts])
        each = "each delays" if "," in items else "delays"
        lines.append(f"- {items}: {each} the next disturbance by {delay}, and the Antlion {back}.")
    return lines


def comma_after_count(text: str) -> str:
    """'Gold Nugget ×10 Clout Snout ×6' -> 'Gold Nugget ×10, Clout Snout ×6' (a list of items with counts)."""
    return re.sub(r"(×\s*\d+(?:\.\d+)?(?:[-–]\d+(?:\.\d+)?)?)\s+(?=[A-Z])", r"\1, ", text)


def nested_table_text(inner: Tag) -> str:
    """A small recipe table inside a table cell ("Flint × 1 | Rope × 1 | [arrow] | Coaching Whistle") as
    one phrase: 'Flint × 1, Rope × 1 → Coaching Whistle.'"""
    cells = [re.sub(r"^x (?=\d)", "× ", clean_text(td.get_text(" "))) for td in inner.find_all(["td", "th"])]
    text = clean_text(" ".join(c for c in cells if c)).replace("Interface arrow right", "→")
    text = comma_after_count(text).replace(", →", " →")
    return f"{text}." if "→" in text else text


def table_to_lines(table: Tag) -> list[str]:
    for inner in table.find_all("table"):
        if inner.find_parent("table") is table:  # innermost-first doesn't matter: one level in practice
            inner.replace_with(f" {nested_table_text(inner)} ")
    for ul in table.find_all(["ul", "ol"]):  # a list in a cell ("Defeat Celestial Champion", "Have no ...")
        items = [clean_text(li.get_text(" ")).rstrip(".") for li in ul.find_all("li")]
        ul.replace_with(f" {'; '.join(i for i in items if i)} ")
    classes = table.get("class") or []
    rows = table.find_all("tr")
    lines = []
    is_infobox = any("infobox" in c for c in classes)
    header = None
    pending_sub: list[int] = []
    carry: dict[int, list] = {}  # column -> [text, rows still covered] for cells with rowspan
    for tr in rows:
        cells = tr.find_all(["th", "td"], recursive=False)
        texts = [dedupe_list(dedupe_repeat(clean_text(c.get_text(" ")))) for c in cells]
        texts = [comma_after_count(re.sub(r"(?<=[A-Za-z]) x(?=\d)", " ×", t)) for t in texts]  # "Log x1" -> "Log ×1"
        texts = [re.sub(r"^(.+?) \(Skill\), \1$", r"\1", t) for t in texts]  # "Picnic Casket (Skill), Picnic Casket"
        texts = [re.sub(r"^(.+?) \d, \1 ([IVX]+)$", r"\1 \2", t) for t in texts]  # "Torch Range 1, Torch Range I"
        if header is not None and not all(c.name == "th" for c in cells):
            # rebuild the full row: cells merged down from rows above (rowspan) fill their columns
            full, col = [], 0
            pending = list(zip(cells, texts))
            idx = 0
            while idx < len(pending) or col in carry:
                if col in carry:
                    full.append(carry[col][0])
                    carry[col][1] -= 1
                    if carry[col][1] <= 0:
                        del carry[col]
                    col += 1
                    continue
                c, t = pending[idx]
                idx += 1
                span = int(c.get("colspan", 1) or 1)
                down = int(c.get("rowspan", 1) or 1)
                for _ in range(span):
                    if down > 1:
                        carry[col] = [t, down - 1]
                    full.append(t)
                    col += 1
            texts = full
        if not any(texts):
            continue
        if is_infobox or (len(cells) == 2 and cells[0].name == "th" and cells[1].name == "td"):
            # label/value row
            if len(texts) == 2 and texts[0] and texts[1]:
                lines.append(f"{texts[0]}: {texts[1]}")
            else:
                lines.append(" | ".join(t for t in texts if t))
            continue
        if all(c.name == "th" for c in cells):
            if header is None:
                # expand merged header cells: colspan=2 "Recipe" covers two columns
                header, sub_slots = [], []
                for c, t in zip(cells, texts):
                    span = int(c.get("colspan", 1) or 1)
                    for _ in range(span):
                        if span > 1 or int(c.get("rowspan", 1) or 1) == 1:
                            sub_slots.append(len(header))  # a second header row may fill these
                        header.append(t)
                pending_sub = sub_slots if any(int(c.get("colspan", 1) or 1) > 1 for c in cells) else []
                continue
            if pending_sub:
                # second header row ("Ingredients", "Notes") names the columns under a merged cell
                for slot, t in zip(pending_sub, texts):
                    header[slot] = f"{header[slot]} {t}".strip() if header[slot] and header[slot] != t else t
                pending_sub = []
                continue
        if header and len(texts) > len(header) and not any(texts[len(header):]):
            texts = texts[:len(header)]  # an empty extra cell at the row's end
        if header and len(header) == len(texts):
            pairs = list(zip(header, texts))
            if len(pairs) > 1 and (pairs[0][0] == "Icon" or (pairs[0][0] in ("", "Item") and (
                    pairs[1][1].startswith(pairs[0][1]) or pairs[0][1].startswith(pairs[1][1])))):
                pairs = pairs[1:]  # an icon column that only repeats the next column's name
            lines.append("; ".join(f"{h}: {v}" if h else v for h, v in pairs if v))
        else:
            lines.append(" | ".join(t for t in texts if t))
    return lines


# ---------- recipe tables (Crock Pot Recipe / Examples sections) ----------
# A recipe table is one row of cells: ingredient icons, "× N" cells (for the icon before them),
# the station (td.tool, e.g. Crock Pot), the result icon, then an optional note.
# In the Recipe section, "× N" on a food category is a minimum Food Value ("Meats × 0.25": at least
# 0.25 Meat value across the 4 slots) and "Filler × 3" is 3 free slots. In Examples it's an item count.
FOOD_CATEGORIES = {
    "Meats", "Monster Foods", "Fishes", "Fish", "Fruit", "Fruits", "Vegetables", "Veggie", "Eggs",
    "Sweetener", "Sweeteners", "Dairy", "Dairy product", "Inedible", "Inedibles", "Frozen", "Fat",
    "Magic", "Decoration", "Seeds",
}
NOTE_MARKERS = {"Prototype": "tip", "Warning": "warning"}  # icons the wiki puts in front of a note


def recipe_row(tr: Tag) -> tuple[list[list], str, str, str]:
    """(ingredients as [name, multiplier or None], station, result, note) for one recipe row.
    Expects icons to have been replaced by their names already."""
    ingredients, station, after = [], None, []
    for td in tr.find_all("td", recursive=False):
        text = clean_text(td.get_text(" "))
        if "tool" in (td.get("class") or []):
            station = text
        elif station is None:
            m = re.fullmatch(r"×\s*([\d.]+(?:\s*/\s*[\d.]+)*)", text)
            if m and ingredients:
                ingredients[-1][1] = m.group(1)
            elif text:
                ingredients.append([text, None])
        elif text:
            after.append(text)
    return ingredients, station or "", (after[0] if after else ""), " ".join(after[1:])


def recipe_requirement(tr: Tag) -> str:
    """Recipe section row -> 'at least 0.25 Meats value + 3 Filler, cooked in a Crock Pot. Filler cannot be Inedibles.'"""
    ingredients, station, _, note = recipe_row(tr)
    parts = []
    for name, mult in ingredients:
        if name == "Filler":
            parts.append(f"{mult or 1} Filler")
        elif name in FOOD_CATEGORIES and mult:
            parts.append(f"at least {mult} {name} value")
        elif mult:
            parts.append(f"{mult}x {name}")
        elif name.endswith(" All"):
            parts.append(f"{name.removesuffix(' All')} (any kind)")  # e.g. fresh or dried Forget-Me-Lots
        else:
            parts.append(name if name in FOOD_CATEGORIES else singular(name))  # one item: 'Corns' -> 'Corn'
    text = " + ".join(parts) + (f", cooked in a {station}" if station else "") + "."
    return f"{text} {note}" if note else text


def singular(name: str) -> str:
    """'Morsels' -> 'Morsel', 'Berries' -> 'Berry', 'Potatoes' -> 'Potato'; leaves 'Forget-Me-Lots' alone."""
    if "-" in name or name.endswith("ss"):
        return name
    if name.endswith("ies"):
        return name[:-3] + "y"
    if re.search(r"(sh|ch|x|o)es$", name):
        return name[:-2]
    return name[:-1] if name.endswith("s") else name


def recipe_example(tr: Tag, product: str) -> str:
    """Examples row -> '1x Monster Meat, 3x Red Cap in Crock Pot (tip: ...)'."""
    ingredients, station, result, note = recipe_row(tr)
    counts: dict[str, float] = {}
    for name, mult in ingredients:
        counts[name] = counts.get(name, 0) + (float(mult) if mult else 1)
    items = []
    for name, n in counts.items():
        n_text = f"{n:g}"
        items.append(f"{n_text}x {singular(name) if n == 1 else name}")
    text = ", ".join(items) + (f" in {station}" if station else "")
    if result and result != product:
        text += f", makes {result}"
    if note:
        first, _, rest = note.partition(" ")
        kind = NOTE_MARKERS.get(first)
        text += f" ({kind}: {rest.rstrip('.')})" if kind and rest else f" (note: {note.rstrip('.')})"
    return text


# How each Usage-table station is written: "{verb} {station}". Anything not listed is a crafting station.
STATION_PHRASES = {
    "Interface arrow right": "crafted",  # the plain arrow: no station needed
    "": "crafted",
    "Blueprint (rare)": "crafted after learning its Blueprint",
    "Cooking": "cooked on a fire",
    "Drying Rack": "dried on a Drying Rack",
    "Birdcage": "given by a bird in a Birdcage when it is fed",
    "Pig King": "given by the Pig King in trade for",
    "Pig King Icon": "given by the Pig King in trade for",
    "Hand": "made by hand from",
    "Pearl's Tea Shop": "bought at Pearl's Tea Shop with",
}


def recipe_usage_line(tr: Tag) -> str:
    """A Usage / crafting table row as a line that names its result first, e.g.
    'Battle Spear: crafted from Gold Nugget ×2, Flint ×2, Twigs ×2 (Wigfrid only)',
    'Gold Flooring ×4: crafted after learning its Blueprint, from Gold Nugget ×1, Rocks ×1',
    'Trail Mix: Birchnut + Berry + Fruit + 1 Filler, cooked in a Crock Pot. Filler cannot be …'."""
    ingredients, station, result, note = recipe_row(tr)
    m = re.match(r"×\s*([\d.]+)\s*", note)  # the result's count sits after it: "× 4", "× 20 Walter"
    if m:
        result, note = f"{result} ×{m.group(1)}", note[m.end():]
    if station in ("Crock Pot", "Portable Crock Pot") and not re.match(rf"({'|'.join(DST_CHARACTERS)})\b", note):
        return f"{result}: {recipe_requirement(tr)}"
    items = []
    for name, mult in ingredients:
        name = name.removesuffix(" All")
        if name in ("Health Decrease", "Sanity Decrease") and mult:
            items.append(f"{mult} {name.split()[0]}")  # Codex Umbra costs health, Phobic Experiment sanity
        else:
            items.append(f"{name} ×{mult}" if mult else name)
    phrase = STATION_PHRASES.get(station)
    if phrase is None:
        article = "an" if station[:1] in "AEIOU" else "a"
        how = f"{'cooked in' if 'Crock Pot' in station else 'crafted at'} {article} {station} from"
    elif phrase.endswith((" from", " with", " for", " fed")):
        how = phrase
    else:
        how = f"{phrase}{',' if 'Blueprint' in phrase else ''} from"
    notes = []
    who = re.match(rf"({'|'.join(map(re.escape, DST_CHARACTERS))})\b\s*", note)
    if who:
        notes.append(f"{who.group(1)} only")
        note = note[who.end():]
    if note.endswith("(Skill)"):
        notes.append(f"needs the {note.removesuffix('(Skill)').strip()} skill")
    elif note:
        notes.append(note.rstrip("."))
    return f"{result}: {how} {', '.join(items)}" + (f" ({'; '.join(notes)})" if notes else "")


def fold_recipe_into_infobox(root: Tag) -> None:
    """The Recipe section repeats the infobox's Food recipe with more detail (which numbers are food
    values, what the filler can't be). Write that into the infobox's Food recipe and drop the section."""
    field = root.select_one('aside.portable-infobox [data-source="foodRecipe"] .pi-data-value')
    if field is None:
        return
    for table in root.select("table.recipe"):
        heading = table.find_previous(["h2", "h3"])
        if heading is not None and clean_text(heading.get_text(" ")) == "Recipe":
            row = table.find("tr")
            if row is not None:
                field.clear()
                field.append(recipe_requirement(row))
                table.decompose()
            return


def is_dst_label(label: str) -> bool:
    l = label.lower()
    return "together" in l or re.search(r"\bdst\b", l) is not None


def source_to_label(source: str) -> str:
    """'attack_period' / 'attackPeriod' -> 'Attack period' (used when the label is only an icon)."""
    s = re.sub(r"([a-z])([A-Z])", r"\1 \2", source).replace("_", " ").replace("-", " ").strip()
    return s[:1].upper() + s[1:].lower() if s else ""


# Infobox fields, by their data-source key. Rules agreed page by page (Crock Pot first);
# a field not listed here is kept as "Label: value".
DROP_FIELDS = {
    "description",    # the in-game examine line, e.g. "Make better food." (flavour, not facts)
    "spawnCode",      # console command name
    "spawnCode dst",
    "priority",       # Crock Pot recipe priority (agreed on Meatballs)
}
FIELD_LABELS = {  # wiki label (often just an icon name) -> the label we write
    "foodType": "Food type",
    "renew": "Renewable (comes back after being killed or destroyed)",
    "equipslot": "Equip slot",
    "heal": "Health restored",
    "hungerbonus": "Hunger change",
    "objectSanity": "Sanity restored",
    "hauntMob": "When haunted",
    "crafting_text": "Crafting ingredients",
    "haunt": "When haunted",
    "lunarAligned": "Lunar aligned",
    "spoil": "Spoils in",
    "stack": "Stack size",
    "foodRecipe": "Food recipe",
    "cooktime": "Cooktime",
    # mob stats (agreed on Deerclops); units and meanings as the wiki's Mobs/DST page defines them
    "health": "Health",
    "walkSpeed": "Walking speed (units per second)",
    "runSpeed": "Running speed (units per second)",
    "mobSanity": "Sanity aura (sanity gained or lost per minute while standing near it)",
    "specialAbility": "Special ability",
    "drops": "Drops",
    "damage": "Damage",
    "attackPeriod": "Attack period (seconds from one attack to the next)",
    "attackRange": "Attack range (in units; 1 unit is the width of a Wall)",
    "iceStaff": "Ice Staff hits to freeze it",
    "sleepDart": "Sleep Darts to put it to sleep",
}

# Playable characters, used to read "(-200/min Wortox)" as a character-specific value.
DST_CHARACTERS = {
    "Wilson", "Willow", "Wolfgang", "Wendy", "WX-78", "Wickerbottom", "Woodie", "Wes", "Maxwell",
    "Wigfrid", "Webber", "Winona", "Warly", "Wortox", "Wormwood", "Wurt", "Walter", "Wanda",
}
OTHER_GAME_CHARACTERS = {"Walani", "Woodlegs", "Wilbur", "Wilba", "Warbucks", "Wheeler"}  # not in DST
_CHARACTER = "|".join(re.escape(c) for c in sorted(DST_CHARACTERS | OTHER_GAME_CHARACTERS, key=len, reverse=True))
CHARACTER_VALUE = re.compile(rf"\(([+-]?[\d.]+(?:/\w+)?) ((?:(?:{_CHARACTER}) ?)+)\)")


def format_levels(value: Tag) -> str:
    """Values split into levels by <hr>: 'Level 1: 250<hr>Level 2: 500' -> 'Level 1: 250; Level 2: 500';
    'Level 3:<br>Silk x6<br>Spider Eggs x1' -> 'Level 3: Silk ×6, Spider Eggs ×1'."""
    value = BeautifulSoup(str(value), "html.parser")  # work on a copy
    for hr in value.find_all("hr"):
        hr.replace_with(" ¦ ")
    parts = []
    for seg in text_with_breaks(value, ",").split("¦"):
        seg = re.sub(r":\s*,", ":", seg.strip(" ,"))
        seg = re.sub(r"\s*,(\s*,)+", ",", seg)
        seg = re.sub(r"\bx(\d)", r"×\1", seg)
        if seg:
            parts.append(seg)
    return "; ".join(parts)


def format_haunt(value: Tag) -> str:
    """'- Panics<br>- Always drops a Spider Gland on death' -> 'Panics. Always drops a Spider Gland on death';
    a heading line like 'Tier 3 Den only:' runs into the line after it."""
    out = ""
    for part in text_with_breaks(value, "|").split("|"):
        part = part.strip(" -.")
        if not part:
            continue
        out += (" " if out.endswith(":") else ". " if out else "") + part
    return out


def text_with_breaks(value: Tag, sep: str) -> str:
    """Text of an infobox value with each <br> turned into sep (the wiki uses <br> as a list separator)."""
    value = BeautifulSoup(str(value), "html.parser")  # work on a copy
    for br in value.find_all("br"):
        br.replace_with(f" {sep} ")
    return clean_text(value.get_text(" "))


def character_value(m: re.Match) -> str:
    """'(-200/min Wortox)' -> '(-200/min for Wortox)'; '(-440/min Wolfgang Willow)' -> 'for Wolfgang and Willow'.
    Values that only apply to characters from other games (Walani) are dropped."""
    names = [n for n in m.group(2).split() if n not in OTHER_GAME_CHARACTERS]
    return f"({m.group(1)} for {' and '.join(names)})" if names else ""


def format_sanity_aura(value: Tag) -> str:
    """'-400/min (in combat)(-200/min Wortox)…-100/min (outside of combat)(-50/min Wortox)…' ->
    '-400/min in combat (-200/min for Wortox, …); -100/min outside of combat (-50/min for Wortox, …)'."""
    text = text_with_breaks(value, " ")
    auras = []
    for m in re.finditer(r"\(([^()]*)\)|([+-]?\d[\d.]*(?:/\w+)?)", text):
        if m.group(2):
            auras.append({"value": m.group(2), "when": "", "characters": []})
        elif auras:
            per_character = CHARACTER_VALUE.fullmatch(f"({m.group(1)})")
            if per_character:
                formatted = character_value(per_character)
                if formatted:
                    auras[-1]["characters"].append(formatted[1:-1])
            else:
                auras[-1]["when"] = m.group(1).strip()
    if not auras:
        return text
    if len(auras) > 1 and any(a["when"] for a in auras):
        for a in auras:
            a["when"] = a["when"] or "otherwise"  # Celestial Champion: '+100/min (out of combat)<br>+400/min'
    parts = []
    for a in auras:
        part = f"{a['value']} {a['when']}".strip()
        if a["characters"]:
            part += f" ({', '.join(a['characters'])})"
        parts.append(part)
    return "; ".join(parts)


def format_damage(value: Tag) -> str:
    """'75 to player(56.25 Wigfrid)150 to mobs' -> '75 to player (56.25 for Wigfrid), 150 to mobs'."""
    text = text_with_breaks(value, ",")
    text = re.sub(r"\(to (players?|mobs)\)", r"to \1", text)  # Bee Queen: '60 (to players)' -> '60 to players'
    text = CHARACTER_VALUE.sub(character_value, text)
    text = clean_text(re.sub(r"\) (?=\d)", "), ", text))
    if text.startswith("(player) / (mob)"):
        return player_mob_damage(text.removeprefix("(player) / (mob)").strip(" ,"))
    return text


def player_mob_damage(text: str) -> str:
    """Celestial Champion: '125 / 166.66 (Roll) (93.75 for Wigfrid), 180 (greater gestalt) (135 for Wigfrid)' ->
    'Roll: 125 to players (93.75 for Wigfrid), 166.66 to mobs; greater gestalt: 180 (135 for Wigfrid)'."""
    parts = []
    for m in re.finditer(r"([\d.]+)(?: / ([\d.]+))? \(([^()]+)\)((?: \([^()]+ for [^()]+\))?)", text):
        players, mobs, attack, who = m[1], m[2], m[3], m[4]
        if mobs:
            parts.append(f"{attack}: {players} to players{who}, {mobs} to mobs")
        else:
            parts.append(f"{attack}: {players}{who}")
    return "; ".join(parts) if parts else text


def format_drops(value: Tag) -> str:
    """'Meat ×8, Deerclops Eyeball<br>Sketch for Deerclops Figure' ->
    'Meat ×8, Deerclops Eyeball ×1, Sketch for Deerclops Figure ×1'. An item with no count drops once."""
    text = text_with_breaks(value, "|")
    text = re.sub(r" x(\d)", r" ×\1", text)                # 'Meat x8' -> 'Meat ×8'
    text = re.sub(r"(×[\d\-–]+) (?=[A-Z])", r"\1, ", text)  # 'Monster Meat ×4 Silk ×4' -> '…×4, Silk ×4'
    segments = [s.strip(" ,.") for s in text.split("|") if s.strip(" ,.")]
    out = []
    for seg in segments:
        items = []
        for item in (i.strip(" .") for i in re.split(r",(?![^()]*\))", seg) if i.strip(" .")):  # commas outside ( )
            if not re.search(r"[\d%:()]|Periodic", item) and not item.endswith(" Items"):
                item += " ×1"  # a group like "Gravedigger Items" has no single count
            items.append(item)
        out.append(", ".join(items))
    # Lines that carry their own label ("Periodic: Manure") or qualifier ("… (Toddler)") are separate
    # groups, so keep them apart with semicolons; otherwise the lines are one list.
    grouped = any(re.match(r"\w[\w ]*:", s) or s.endswith(")") for s in out)
    text = clean_text(("; " if grouped else ", ").join(out))
    # "Blueprint (rare) (The Lazy Deserter, Turf-Raiser Helm)" -> "Blueprint (rare) for The Lazy Deserter and Turf-Raiser Helm"
    return re.sub(r"(Blueprint(?: \(rare\))?) \((?!rare\))([^()]+)\)",
                  lambda m: f"{m[1]} for {join_and([x.strip() for x in m[2].split(',')])}", text)


def join_and(items: list[str]) -> str:
    """['A', 'B', 'C'] -> 'A, B and C'."""
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " and " + items[-1]


def format_special_ability(value: Tag) -> str:
    """'AoE attack. Destroys structures and trees<br>Freezes enemies' -> '… trees. Freezes enemies'."""
    parts = [p.strip().rstrip(".") for p in text_with_breaks(value, "|").split("|") if p.strip()]
    return ". ".join(parts)


ATTACK_STATS = re.compile(
    r"Damage: (?P<damage>[^|]+?) \| Damage to mobs: (?P<mobs>[^|]+?) \| Period: (?P<period>[^|]+?) \| Range: (?P<range>[^|]+?)"
)


def format_attack_stats(text: str) -> str | None:
    """A boss attack's stat box, 'Damage: 75 | Damage to mobs: 150 | Period: 4 | Range: 12', written with
    the infobox's labels (agreed on Deerclops). None if text isn't a stat box."""
    m = ATTACK_STATS.fullmatch(clean_text(text))
    if not m:
        return None
    return (f"Damage: {m['damage']} to players, {m['mobs']} to mobs. "
            f"{FIELD_LABELS['attackPeriod']}: {m['period']}. Attack range (in units): {m['range']}.")


STAT_BOX = re.compile(r"\w[\w ]*: [^|:]+(?: \| \w[\w ]*: [^|:]+)+")


def format_stat_box(text: str) -> str | None:
    """Any other stat box, written like the attack ones: 'Range: 24 | Cooldown: 14s | Sleep duration: 10s' ->
    'Range (in units): 24. Cooldown: 14 seconds. Sleep duration: 10 seconds.' None if text isn't one."""
    text = clean_text(text)
    if not STAT_BOX.fullmatch(text):
        return None
    parts = []
    for part in text.split(" | "):
        label, value = part.split(": ", 1)
        if label == "Range":
            label = "Range (in units)"
        value = re.sub(r"^([\d.]+)s$", r"\1 seconds", value)
        parts.append(f"{label}: {value}.")
    return " ".join(parts)


# Infoboxes whose "a / b / c" damage is per size of what deals it (Antlion's attack is its Sand Spikes).
SIZED_DAMAGE = {"Antlion": "Sand Spike", "Sand Spike": "Sand Spike"}
SIZES = ("small", "medium", "large")


def sized_damage(text: str, thing: str) -> str:
    """'50 / 75 / 100 to player, 100 / 150 / 200 to mobs' -> 'small Sand Spike: 50 to players, 100 to mobs; …'."""
    m = re.fullmatch(r"([\d.]+) / ([\d.]+) / ([\d.]+) to players?, ([\d.]+) / ([\d.]+) / ([\d.]+) to mobs", text)
    if not m:
        return text
    return "; ".join(f"{size} {thing}: {m[i + 1]} to players, {m[i + 4]} to mobs" for i, size in enumerate(SIZES))


def sized_health(text: str, thing: str) -> str:
    """'25 / 65 / 100' -> 'small Sand Spike: 25; medium Sand Spike: 65; large Sand Spike: 100'."""
    values = [v.strip() for v in text.split("/")]
    if len(values) != len(SIZES) or not all(re.fullmatch(r"[\d.]+", v) for v in values):
        return text
    return "; ".join(f"{size} {thing}: {v}" for size, v in zip(SIZES, values))


EQUIP_SLOTS = {"Equip slot hud": "hand", "Equip slot head hud": "head", "Equip slot body hud": "body"}


def format_tool(text: str) -> str:
    """'Can be Hammered Hammer' -> 'can be hammered with a Hammer'; keeps a trailing '(Only Common Trap)'."""
    m = re.fullmatch(r"Can be (\w+) ([\w' ]+?)(?: (\(.*\)))?", text)
    if not m:
        return text
    return f"can be {m[1].lower()} with a {m[2]}" + (f" {m[3]}" if m[3] else "")


FIELD_FORMATTERS = {  # data-source -> function(value element) -> text
    "mobSanity": format_sanity_aura,
    "damage": format_damage,
    "drops": format_drops,
    "specialAbility": format_special_ability,
    "walkSpeed": lambda v: text_with_breaks(v, ","),
    "runSpeed": lambda v: text_with_breaks(v, ","),
    "attackRange": lambda v: text_with_breaks(v, ","),
    "diet": lambda v: text_with_breaks(v, ","),  # its food-type icons are dropped earlier
    "equipslot": lambda v: EQUIP_SLOTS.get(clean_text(v.get_text(" ")), clean_text(v.get_text(" "))),
    "repaired_by_sewing": lambda v: "yes, with a Sewing Kit",
    "tool": lambda v: format_tool(clean_text(v.get_text(" "))),
    "hauntMob": lambda v: format_haunt(v),
    "haunt": lambda v: format_haunt(v),
    "droppedBy": lambda v: comma_after_count(text_with_breaks(v, ",")),
    "foodValue": lambda v: comma_after_count(clean_text(v.get_text(" "))),
    "biome": lambda v: text_with_breaks(v, ","),
    # a character's modifiers, one per line: "1.1× to 2× from negative auras<br>1.1× or 1.25× at dusk"
    "damage dst": lambda v: text_with_breaks(v, ";"),
    "sanity mult dst": lambda v: text_with_breaks(v, ";"),
    "hunger mult dst": lambda v: text_with_breaks(v, ";"),
    "item dst": lambda v: comma_after_count(clean_text(v.get_text(" "))).strip(" ,"),
    "start item dst": lambda v: comma_after_count(clean_text(v.get_text(" "))).strip(" ,"),
    # "Pure Horror x2 (for Wilson)" -> "Pure Horror ×2 (Wilson only)"
    "crafting_text": lambda v: re.sub(r"\(for (\w+)\)", r"(\1 only)", re.sub(r"\bx(\d)", r"×\1", clean_text(v.get_text(" ")))),
    "lunarAligned": lambda v: "yes",
}
SUMMARY_FIELDS = ("perk", "canBeBurned")  # merged into one sentence under the infobox title
CRAFTING_FIELDS = ("ingredient1", "tier", "filter")  # written together, in this order
FILTER_SEPARATOR = ";"  # placed after each crafting-menu icon name so the names can be split again
# A food's stats row: written as "Restores: 62.5 Hunger, 3 Health, 5 Sanity"
FOOD_STATS = {"hungerRestored": "Hunger", "hpRestored": "Health", "sanityRestored": "Sanity"}


def stat_value(cell: Tag, unit: str = "") -> str:
    """A stat cell is the normal value, then (after <br>) values for specific characters:
    '-3<br>0 (Wanda)' with unit 'Health' -> '-3 Health (0 for Wanda)'."""
    segments, cur = [], []
    for node in cell.children:
        if isinstance(node, Tag) and node.name == "br":
            segments.append(clean_text("".join(cur))); cur = []
        else:
            cur.append(node.get_text(" ") if isinstance(node, Tag) else str(node))
    segments.append(clean_text("".join(cur)))
    main, *others = [s for s in segments if s]
    extras = []
    for o in others:
        m = re.fullmatch(r"(\S+) \((.+)\)", o)
        extras.append(f"{m.group(1)} for {m.group(2)}" if m else o)
    main = f"{main} {unit}" if unit else main
    return main + (f" ({'; '.join(extras)})" if extras else "")


def format_ingredients(text: str) -> str:
    """'Cut Stone ×3 Charcoal ×6 Twigs ×6' -> 'Cut Stone ×3, Charcoal ×6, Twigs ×6';
    'Morsel ×3 (Wilson only)' -> 'Morsel ×3 (Wilson only)'."""
    tail = ""
    m = re.search(r"\(([^()]*)\)$", text)
    if m:
        tail, text = f" ({m.group(1).strip()})", text[:m.start()]
    parts = re.findall(r"(.+?) ?×([\d.]+)", text)
    return (", ".join(f"{name.strip()} ×{qty}" for name, qty in parts) if parts else text.strip()) + tail


def summary_sentence(fields: dict[str, str]) -> str:
    parts = []
    if fields.get("perk"):
        parts.append(fields["perk"].rstrip(".") + ".")
    if fields.get("canBeBurned"):
        parts.append("It can be burned.")
    return " ".join(parts)


def crafting_lines(fields: dict[str, str]) -> list[str]:
    lines = []
    if fields.get("ingredient1"):
        lines.append(f"Crafting ingredients: {format_ingredients(fields['ingredient1'])}")
    if fields.get("tier"):
        tier = fields["tier"]
        station = "none (always available)" if tier.lower() == "always available" else tier
        lines.append(f"Crafting station needed: {station}")
    if fields.get("filter"):
        tabs = [t.strip() for t in fields["filter"].split(FILTER_SEPARATOR) if t.strip()]
        lines.append(f"Crafting menu tabs: {', '.join(tabs)}")
    return lines


def pi_items(container: Tag, name: str = "") -> list[str]:
    lines, fields, crafting_at = [], {}, None
    for item in container.find_all(class_="pi-data"):
        outer = item.find_parent(class_="pi-data")
        if outer is not None and container in outer.parents:
            continue  # part of a tabbed panel, written by tabbed_recipe_lines below
        if item.find(class_="pi-data") is not None:
            lines.extend(tabbed_recipe_lines(item, name))
            continue
        label = item.find(class_="pi-data-label")
        value = item.find(class_="pi-data-value")
        if not value:
            continue
        source = item.get("data-source") or ""
        formatter = FIELD_FORMATTERS.get(source) or (format_levels if value.find("hr") else None)
        value_text = dedupe_list(formatter(value) if formatter else clean_text(value.get_text(" ")))
        if source == "damage" and name in SIZED_DAMAGE:
            value_text = sized_damage(value_text, SIZED_DAMAGE[name])
        if source == "health" and name in SIZED_DAMAGE:
            value_text = sized_health(value_text, SIZED_DAMAGE[name])
        if source in DROP_FIELDS:
            continue
        if source in SUMMARY_FIELDS or source in CRAFTING_FIELDS:
            fields[source] = value_text
            if source in CRAFTING_FIELDS and crafting_at is None:
                crafting_at = len(lines)  # the crafting block goes where its first field was
            continue
        if not value_text.strip(" ,;"):
            continue  # e.g. a character's crafting-filter icon, dropped earlier
        if source == "foodType":
            # "Meat Food Type" / "Goodies Goodies": the icon's name repeats the label or the value
            value_text = dedupe_repeat(value_text.removesuffix(" Food Type"))
        label_text = FIELD_LABELS.get(source) or (clean_text(label.get_text(" ")) if label else "")
        if not label_text:
            label_text = source_to_label(source)
        lines.append(f"{label_text}: {value_text}" if label_text else value_text)
    if crafting_at is not None:
        lines[crafting_at:crafting_at] = crafting_lines(fields)
    summary = summary_sentence(fields)
    if summary:
        lines.insert(0, summary)  # sits right under the infobox title, so no need to repeat the name
    return lines


def tabbed_recipe_lines(item: Tag, name: str) -> list[str]:
    """A crafting panel with one tab per recipe ("Normal", "Wilson"), each a small infobox of its own.
    The normal recipe is written like any infobox; another tab's recipe goes on one line."""
    lines = []
    for panel in item.select("article.tabber__panel"):
        tab = item.find(id=panel.get("aria-labelledby"))
        label = clean_text(tab.get_text(" ")) if tab else ""
        aside = panel.find("aside") or panel
        sub = pi_items(aside, name)
        if label in ("", "Normal"):
            lines.extend(sub)
        elif sub:
            parts = [l.removeprefix("Description: ").rstrip(".") for l in sub]
            lines.append(f"{label}'s recipe: " + ". ".join(parts))
    return lines


def label_for(cell: Tag) -> str:
    """Text of a label cell, or its data-source name when the label is only an icon."""
    text = clean_text(cell.get_text(" "))
    return text or source_to_label(cell.get("data-source") or "")


def pi_horizontal_lines(container: Tag) -> list[str]:
    """Infobox rows laid out as a row of labels over a row of values, e.g. a food's
    Hunger / Health / Sanity icons above '25 20 15'. Pairs each value with its label."""
    lines = []
    for table in container.select("table.pi-horizontal-group"):
        cells = table.select("td.pi-horizontal-group-item, tbody td")
        if cells and all(td.get("data-source") in FOOD_STATS for td in cells):
            stats = [stat_value(td, FOOD_STATS[td["data-source"]]) for td in cells if clean_text(td.get_text(" "))]
            if stats:
                lines.append("Restores: " + ", ".join(stats))
            table.decompose()
            continue
        labels = [label_for(th) for th in table.select("th.pi-horizontal-group-item, thead th")]
        values = [clean_text(td.get_text(" ")) for td in table.select("td.pi-horizontal-group-item, tbody td")]
        caption = table.find("caption")
        pairs = [f"{l}: {v}" if l else v for l, v in zip(labels, values) if v]
        if pairs:
            prefix = f"{clean_text(caption.get_text(' '))}: " if caption and clean_text(caption.get_text(" ")) else ""
            lines.append(prefix + "; ".join(pairs))
        table.decompose()
    for group in container.select("section.pi-smart-group"):
        labels = [label_for(h) for h in group.select(".pi-smart-data-label")]
        values = [clean_text(v.get_text(" ")) for v in group.select(".pi-smart-data-value")]
        pairs = [f"{l}: {v}" if l else v for l, v in zip(labels, values) if v]
        if pairs:
            lines.append("; ".join(pairs))
        group.decompose()
    return lines


def portable_infobox_lines(aside: Tag) -> list[str]:
    lines = []
    title = aside.find(class_="pi-title")
    name = clean_text(title.get_text(" ")) if title else ""
    if name:
        lines.append(name)
    lines.extend(pi_horizontal_lines(aside))
    # Infoboxes can have their own tabs (e.g. one per game). Keep the DST tab if there is one,
    # otherwise keep every tab with its label so values from different games aren't mixed up.
    tabs = aside.select(".pi-section-tab")
    contents = aside.select(".pi-section-content")
    if tabs and contents:
        labels = {t.get("data-ref"): clean_text(t.get_text(" ")) for t in tabs}
        dst = [c for c in contents if is_dst_label(labels.get(c.get("data-ref"), ""))]
        for c in (dst or contents):
            label = labels.get(c.get("data-ref"), "")
            items = pi_items(c, name)
            if items and not dst and label:
                lines.append(f"[{label}]")
            lines.extend(items)
        for c in contents:
            c.decompose()  # so the other tabs' values aren't picked up below
    lines.extend(pi_items(aside, name))
    return lines


TABBER_PANEL_CLASSES = ("tabbertab", "tabber__panel", "wds-tab__content")
TAB_LABEL_ATTRS = ("data-mw-tabber-title", "data-title", "data-tabber-title", "title")


def tabber_panels(tabber: Tag) -> list[tuple[str, Tag]]:
    panels = []
    for el in tabber.find_all(True):
        classes = el.get("class") or []
        if any(c in TABBER_PANEL_CLASSES for c in classes):
            label = next((el.get(a) for a in TAB_LABEL_ATTRS if el.get(a)), "")
            panels.append((clean_text(label), el))
    return panels


# Character examine quotes ("–Wilson", "–Woodie, when examining a Beefalo") are noise for Q&A.
QUOTE_LINE = re.compile(r"^\s*[–—]\s*[A-Z][\w\-' ]{1,30}(,.*)?$")  # en/em dash only: "- " is a list item


def is_quote_noise(text: str) -> bool:
    if text.startswith("You may be looking for") or "This article may contain" in text:
        return True
    if len(text) < 120 and ("Main article:" in text or "See also:" in text):
        return True
    if QUOTE_LINE.match(text) or "when examining" in text:
        return True
    t = text.strip()
    return len(t) < 200 and t[:1] in "“\"" and t[-1:] in "”\""


def is_character_portrait(name: str) -> bool:
    """'Wigfrid Portrait' (a character's face next to a value) is dropped; 'Pleasant Portrait' is an item."""
    who = name.removesuffix(" Portrait")
    return who != name and (who in DST_CHARACTERS or who in OTHER_GAME_CHARACTERS or who in ("", "Portrait", "Waxwell", "Wonkey"))


def icon_name(img: Tag) -> str:
    """What an icon stands for: its link's title, else its alt text, else its file name."""
    parent_a = img.find_parent("a")
    name = (parent_a.get("title") if parent_a and parent_a.get("title") else img.get("alt")) or ""
    if not name.strip():
        # last resort: the file name, e.g. ".../thumb/Hunger.png/32px-Hunger.png" -> "Hunger"
        src = img.get("data-src") or img.get("src") or ""
        name = urllib.parse.unquote(src.split("?")[0].rstrip("/").split("/")[-1])
        name = re.sub(r"^\d+px-", "", name).replace("_", " ")
    name = re.sub(r"\.(png|gif|jpe?g|webp|svg)$", "", name.strip(), flags=re.I)
    for suffix in DST_SUFFIXES:
        name = name.removesuffix(suffix)  # links to DST pages: "Nitre/DST" -> "Nitre"
    name = re.sub(r" \(DST\)$| DST$", "", name)  # "Empty Bottle (DST)", "Abigail's Flower DST" -> plain name
    if is_character_portrait(name):
        # a character's face next to a value ("(Webber only)"): the character's name
        name = {"Waxwell": "Maxwell"}.get(name.removesuffix(" Portrait"), name.removesuffix(" Portrait"))
    return re.sub(r"^l?ink=\s*#?\s*", "", name)  # broken wiki markup: title "link= #Tallbird" -> "Tallbird"


ICON_LIST_FIELDS = ("spawnFrom", "spawns", "droppedBy", "item dst", "start item dst")  # infobox fields that list mobs as a row of icons


def icon_holder(img: Tag) -> Tag:
    """The icon's link when the link holds nothing else, otherwise the image itself."""
    parent = img.parent
    return parent if parent is not None and parent.name == "a" and not parent.get_text(strip=True) else img


def icon_before_icon(img: Tag) -> bool:
    """True for an icon in a table cell that is directly followed by another icon (a list of items)."""
    in_cell = (img.find_parent(["td", "th"]) is not None and img.find_parent("aside") is None) or img.find_parent("dd") is not None
    field = img.find_parent(class_="pi-data")
    spawn_field = field is not None and field.get("data-source") in ICON_LIST_FIELDS
    if not (in_cell or spawn_field):
        return False
    sib = icon_holder(img).next_sibling
    while sib is not None and isinstance(sib, NavigableString) and not sib.strip():
        sib = sib.next_sibling
    return isinstance(sib, Tag) and (sib.name == "img" or (sib.name == "a" and sib.find("img") is not None
                                                           and not sib.get_text(strip=True)))


def repeats_neighbour(img: Tag, name: str) -> bool:
    """True when the text right after the icon starts with its name, or the text right before ends with it."""
    holder = img.parent if img.parent is not None and img.parent.name == "a" and not img.parent.get_text(strip=True) else img
    for step in ("next_sibling", "previous_sibling"):
        sib = getattr(holder, step)
        while sib is not None and isinstance(sib, NavigableString) and not sib.strip():
            sib = getattr(sib, step)
        if sib is None:
            continue
        text = clean_text(sib.get_text(" ") if isinstance(sib, Tag) else str(sib))
        if text and (text.startswith(name) if step == "next_sibling" else text.endswith(name)):
            return True
    return False


SENTENCE_END = (".", "!", "?", ":")


def as_sentence(text: str) -> str:
    """Add a full stop unless the text already ends a sentence, e.g. a banner run into the next line."""
    return text if not text or text.endswith(SENTENCE_END) else text + "."


def end_lines_as_sentences(root: Tag):
    """A line break inside a paragraph ends a sentence: "Only during the Event: Winter's Feast<br>During…"."""
    for p in root.find_all("p"):
        if p.find_parent("table"):
            continue  # table cells (Sanity's "• … <br>• …" lists) haven't been reviewed yet
        for br in p.find_all("br"):
            before = clean_text("".join(
                s.get_text(" ") if isinstance(s, Tag) else str(s) for s in reversed(list(br.previous_siblings))
            ))
            br.replace_with(". " if before and not before.endswith(SENTENCE_END) else " ")


def list_item_text(li: Tag) -> str:
    """A bullet with its sub-bullets, each written as its own sentence."""
    subs = [sub.extract() for sub in li.find_all(["ul", "ol"], recursive=False)]
    parts = [re.sub(r"(?<= )x(?=\d)", "×", clean_text(li.get_text(" ")))]  # "Meat x6" -> "Meat ×6"
    for sub in subs:
        parts += [list_item_text(item) for item in sub.find_all("li", recursive=False)]
    parts = [t for t in parts if t]
    if len(parts) > 1 and introduces_list(parts[0]):
        parts[0] += ":"  # "General domestication strategy: Bond a Beefalo…", "…too because: It's…"
    return " ".join([as_sentence(t) for t in parts[:-1]] + parts[-1:])


INTRO_WORDS = {"because", "include", "includes", "including", "like", "following"}


def introduces_list(text: str) -> bool:
    """A bullet that only leads into its sub-bullets: a short label, or a sentence cut off at "because"."""
    if text.endswith(SENTENCE_END):
        return False
    words = text.split()
    return len(words) <= 4 or words[-1].lower() in INTRO_WORDS


def dishes_line(line: str) -> str | None:
    """A Dishes table row: rows only in Shipwrecked or Hamlet are dropped (single-player expansions);
    'DLC: Reign of Giants icon, Don't Starve Together icon' -> 'Added in: Reign of Giants, Don't Starve Together'.
    Rows without a DLC are base-game dishes."""
    m = re.search(r"DLC: ([^;]*);", line)
    if not m:
        return line
    if not re.search(r"Don't Starve Together|DST", m.group(1)):
        return None
    games = m.group(1).replace(" icon", "").replace("DST", "Don't Starve Together")
    return line.replace(m.group(0), f"Added in: {games};")


# Pages that tag items with game icons ("Lucky Fan [DST icon]", "Ceviche [Shipwrecked icon][DST icon]").
GAME_ICON_PAGES = {"Overheating", "Freezing", "Winter", "Day-Night Cycle", "Seasons"}
GAME_ICONS = {"Don't Starve Together icon": "DST", "DST icon": "DST", "Reign of Giants icon": "Reign of Giants",
              "Shipwrecked icon": "Shipwrecked", "Hamlet icon": "Hamlet", "Don't Starve icon": "Don't Starve"}


def game_icon(node) -> str | None:
    """The game a game-icon image (or a link holding only one) stands for."""
    if not isinstance(node, Tag):
        return None
    img = node if node.name == "img" else node.find("img") if node.name == "a" and not node.get_text(strip=True) else None
    return GAME_ICONS.get(re.sub(r"\.png$", "", img.get("alt") or "")) if img is not None else None


def mark_game_icons(root: Tag) -> None:
    """A run of game icons after an item: drop it if the item is in DST (a DST or Reign of Giants icon -
    Reign of Giants content is all in DST); otherwise replace it with "(Shipwrecked only)" etc., so the
    page's line fixes can drop the item."""
    for img in root.find_all("img"):
        holder = icon_holder(img)
        if holder.parent is None or not game_icon(holder):
            continue  # already handled as part of an earlier run
        run, sib = [holder], holder.next_sibling
        while sib is not None and (game_icon(sib) or (isinstance(sib, NavigableString) and not sib.strip())):
            if game_icon(sib):
                run.append(sib)
            sib = sib.next_sibling
        games = [game_icon(h) for h in run]
        only = [g for g in dict.fromkeys(games) if g not in ("DST", "Reign of Giants")]
        marker = "" if len(only) < len(set(games)) else f" ({' and '.join(only)} only) "
        before = holder.previous_sibling
        if isinstance(before, NavigableString) and re.search(r"\bin\s*$", before, re.I):
            # the icon is the noun: "In [DST icon] only, Woodie's beard..." -> the game's name
            names = [{"DST": "Don't Starve Together"}.get(g, g) for g in dict.fromkeys(games)]
            marker = " " + " and ".join(names) + " "
        for h in run[1:]:
            h.decompose()
        run[0].replace_with(marker)


# Icons whose link goes to a general page but whose picture is a specific item: name the item.
# Sanity's tables link Grilled Watermelon to "Watermelon" and Shadow Knight to "Shadow Pieces".
PAGE_ICON_NAMES = {
    "Sanity": {alt: alt for alt in (
        "Grilled Watermelon", "Cooked Coffee Beans", "Roasted Onion", "Roasted Garlic", "Cooked Kelp Fronds",
        "Blue Cap", "Green Cap", "Exotic Flower", "Fried Blooming Tuber",
        "Brew of Phobic Abatement", "Brew of Phobic Abrogation", "Flask of Sanguine Mixture",
        "Canteen of Sanguine Mixture", "Dram of Psychic Fortitude", "Tumblerful of Psychic Fortitude",
        "Sulfuric Crystals of Lime", "Sulfuric Crystals of Saltpeter", "Baby Tentacle", "Shadow Tentacle",
        "Swimming Horror", "Shadow Knight", "Shadow Bishop", "Shadow Rook", "Retinazor", "Spazmatism",
        "Ancient Fuelweaver", "Blighted Hound Batilisk", "Blighted Rock Master", "Blighted Great Depths Worm")}
    | {"Flower rose": "Rose", "Klaus2": "Enraged Klaus"},
}

# Sanity's tables list items from every game in one row; these aren't in DST
# (the wiki's Exclusivity template on each item's page names only Don't Starve, Shipwrecked or Hamlet).
SANITY_NOT_DST = {
    "Magic Water", "Brainy Matter", "Caviar", "Iced Tea", "Tea", "Mussel Bouillabaise", "Sweet Potato Souffle",
    "Tropical Bouillabaisse", "Feijoada", "Steamed Ham Sandwich", "Cooked Lotus Root", "Piratihatitator",
    "Hogus Porkusator", "Snake Bone Soup", "Bamboo Patch", "Viney Bush", "Nettle Vine", "Coffee Plant", "Coconut",
    "Jungle Tree Seed", "Jungle Burr", "Seed Pod", "Lotus Flower", "Fried Blooming Tuber", "Seashell",
    "Exotic Flower", "Cooked Coffee Beans", "Coffee", "Cooked Bean Bugs", "Cooked Gummy Slug", "Gummy Cake",
    "Slot Machine", "Vortex Cloak", "Dragoon Heart", "Shark Fin Soup", "Limpets", "Seaweed", "Bean Bugs",
    "Gummy Slug", "Flytrap Stalk", "Poison Dartfrog Legs", "Prime Ape", "Shark Fin", "Mussel",
    "Eye of the Tiger Shark", "Electric Isosceles", "Queen Womant", "Magic Flower", "Wildbore",
    "Bottlenose Ballphin", "Parrot Pirate", "Sand Castle", "Brainy Sprout", "Slanty Shanty", "Royal Crown",
    "Tropical Parasol", "Limestone Suit", "Windbreaker", "Sleek Hat", "Pirate Hat", "Pith Hat", "Scorpion",
    "Gas Mask", "Gnat Swarm", "Snaptooth", "Viper", "Snake", "Crocodog", "Sea Hound", "Crabbit", "Pirate Ghost",
    "Spider Monkey", "Vampire Bat", "Palm Treeguard", "Swimming Horror", "BFB", "Pugalisk", "Ancient Herald",
    "Iron Hulk", "Sealnado",
}
SANITY_DROP_CLAUSES = (  # whole clauses about other games
    "Eating Banana, Cooked Banana as Wilbur", "Entering map boundaries in Shipwrecked",
    "Spawning Abigail in singleplayer", "Riding a wave on a Surfboard", "Throwing Rawling",
    "Digging through a Dung Pile", "Using a Codex Umbra", "Sneezing", "Being on land as Woodlegs",
    "Being Poisoned", "Wearing Silver Necklace", "Wearing Shark Tooth Crown",
)
SANITY_MAXIMUMS = [
    "- WX-78: 100-440 (depending on how many Processing Circuits and Super-Processing Circuits are installed)",
    "- Wickerbottom: 250",
    "- Wilson, Wendy, Wolfgang, Woodie, Maxwell, Warly, Wormwood, Winona, Walter, Wanda: 200",
    "- Wurt: 150-200 (depending on King of the Merms)",
    "- Wortox: 150",
    "- Willow, Wigfrid: 120",
    "- Webber: 100",
    "- Wes: 75",
]
SANITY_STAY_SANE = [
    "- Wendy: 0.75x Sanity is lost while in darkness or near monsters.",
    "- Willow: gains Sanity while near a fire.",
    "- Maxwell: Sanity is restored at a rate of 6.75 points per minute.",
    "- Wigfrid: gains Sanity after killing Mobs.",
    "- Wormwood: gains Sanity when planting most Plants, and has no sanity drain from Wetness itself or Wet Items.",
    "- Wurt: has no sanity drain from Wetness itself or Wet Items. Gains Sanity when holding Fish.",
    "- Wanda: takes half the sanity drain from staff items when middle-aged, and a quarter the sanity drain when "
    "old-aged. Loses only a third the usual sanity drain from equippable Shadow Items (the Dark Sword and "
    "Night Armor) when middle-aged, and no sanity drain when old-aged.",
]


def sanity_line(line: str) -> str | None:
    """A Sanity table row: drop items and clauses from other games, merge repeated icons ("Klaus, Klaus"),
    turn the "• clause, • clause" cell into sentences. The two character lists are rewritten DST-only."""
    if line.startswith("100-440 Max Sanity"):
        return "\n".join(SANITY_MAXIMUMS)
    if line.startswith("Wendy - 0.75x Sanity"):
        return "\n".join(SANITY_STAY_SANE)
    m = re.match(r"(Action|Name): (.*?); (Sanity(?: \(/min\))?: .*)$", line)
    if not m:
        return line
    if "Being near a fire as Willow; Sanity (/min): ≤+10" in line:
        return None  # Don't Starve's value; the DST row (≤+11) is kept
    names = sorted(SANITY_NOT_DST, key=len, reverse=True)
    clauses, value_note = [], ""
    for c in m.group(2).split("•"):
        c = re.sub(r" \((?:Don't Starve Together|Reign of Giants|Shipwrecked)(?: icon)?\)|, Don't Starve Together$", "",
                   c.strip(" ,."))
        if not c or c.startswith(SANITY_DROP_CLAUSES) or "(Hamlet icon)" in c:
            continue
        c = c.replace(" or holding Rawling", "").replace("Using a Ice Staff", "Using an Ice Staff")
        c = c.replace("Playing as Maxwell (character)", "Playing as Maxwell")
        if c == "Freezing as Willow":  # the table's base value; Willow's page gives it after her modifier
            value_note = "; Notes: Before Willow's 1.1x Sanity modifier, which makes it -110/min (-1.833/s)."
        # Monster Tartare's own page: +10 Sanity, "unlike Monster Lasagna" (-20); it's already in the +10 row
        c = c.replace("Eating Monster Lasagna, Monster Tartare", "Eating Monster Lasagna")
        for name in names:
            n = re.escape(name)
            c = re.sub(rf", {n}(?=,|$| as | when )", "", c)  # a later item in the list
            c = re.sub(rf"(?<= ){n}, ", "", c)  # the first item, after the verb
        if any(re.search(rf"(^| ){re.escape(n)}$", c) for n in names):
            continue  # its only item is from another game
        head, *rest = c.split(", ")
        kept = []
        for t in rest:  # the same icon twice: "Reading Books, Books", "Spider Warrior, ..., Spider Warrior"
            if t not in kept and not head.endswith(" " + t):
                kept.append(t)
        clauses.append(", ".join([head] + kept))
    if not clauses:
        return None
    value = m.group(3).replace("+20, +6.75 in Don't Starve Together", "+6.75")
    value = re.sub(r", (?=\(|per |of )", " ", value)  # "-6, per item", "Set to 1/2, of maximum"
    return f"{m.group(1)}: {'. '.join(clauses)}; {value}{value_note}"


GAME_ONLY = r" \((?:Shipwrecked|Hamlet|Don't Starve)(?: and (?:Shipwrecked|Hamlet|Don't Starve))* only\)"


def game_icon_line(line: str) -> str | None:
    """Pages in GAME_ICON_PAGES: drop what mark_game_icons marked "(Shipwrecked only)" etc. -
    a table row about such an item, an item in a row's list, or a "Name (Hamlet only): 10 seconds." sentence.
    Also drops tips marked "(Not applicable in Don't Starve Together)"."""
    if "(Not applicable in Don't Starve Together)" in line:
        return None
    first = line.split("; ", 1)[0]
    if ": " in first and re.search(GAME_ONLY, first) and not re.search(r", |\. ", first):
        return None  # "Item: Wilba (Hamlet only); Insulation: Immune; ..."
    line = re.sub(r", [^,;:.]+?" + GAME_ONLY + r"(?=[,;])", "", line)  # "Fire Pit, Chiminea (Shipwrecked only)"
    line = re.sub(r"(?<=\. )[^.:;]+?" + GAME_ONLY + r"(?:: [^.]*)?(?:\. |$)", "", line)  # "Iced Tea (Hamlet only)."
    # the icon and the link both name it: "Beard Magnificent Beard", "Werebeaver, ... Woodie's Wereforms"
    line = re.sub(r"\bBeard (Magnificent|Silky Smooth) Beard", r"\1 Beard", line)
    line = line.replace("Werebeaver, Weremoose, Weregoose Woodie's Wereforms",
                        "Woodie's Wereforms (Werebeaver, Weremoose, Weregoose)")
    return line


def character_grid(paragraph: str) -> str:
    """Characters' list is a grid of 3 lines per row: portraits, names, descriptions ("Wilson | Willow | Wolfgang"
    twice, then "Grows a magnificent beard. | ..."). -> "- Wilson: Grows a magnificent beard." """
    lines = paragraph.split("\n")
    if len(lines) % 3 or any(lines[i] != lines[i + 1] for i in range(0, len(lines), 3)):
        return paragraph
    out = []
    for i in range(0, len(lines), 3):
        names, descs = lines[i].split(" | "), lines[i + 2].split(" | ")
        if len(names) != len(descs):
            return paragraph
        out += [f"- {n}: {d}" for n, d in zip(names, descs)]
    return "\n".join(out)


PAGE_PARAGRAPH_FIXES = {"Characters": character_grid}  # run on each paragraph, after the line fixes

PAGE_LINE_FIXES = {"Dishes": dishes_line, "Sanity": sanity_line} | {p: game_icon_line for p in GAME_ICON_PAGES}  # run on every line of the page, after the edits above


def apply_page_edits(paragraphs: list[str], page: str) -> list[str]:
    # wiki maintenance notice: "Harp Statue | This article is incomplete ... Please help to improve the article"
    paragraphs = [p for p in paragraphs if "Please help to improve the article" not in p]
    for old, new in PAGE_EDITS.get(page, []):
        hits = [i for i, p in enumerate(paragraphs) if old in p]
        assert hits, f"{page}: page edit text not found: {old[:60]!r}"
        for i in hits:
            paragraphs[i] = paragraphs[i].replace(old, new)
    for prefix in PAGE_DROP_LINES.get(page, []):
        found = False
        for i, p in enumerate(paragraphs):
            lines = p.split("\n")
            kept = [line for line in lines if not line.startswith(prefix)]
            found |= len(kept) < len(lines)
            paragraphs[i] = "\n".join(kept)
        assert found, f"{page}: line to drop not found: {prefix!r}"
    fix = PAGE_LINE_FIXES.get(page)
    if fix:
        paragraphs = ["\n".join(l for l in map(fix, p.split("\n")) if l is not None) for p in paragraphs]
    if page in PAGE_PARAGRAPH_FIXES:
        paragraphs = [PAGE_PARAGRAPH_FIXES[page](p) for p in paragraphs]
    return [p for p in paragraphs if p.strip()]


def html_to_paragraphs(html: str, page: str = "") -> list[str]:
    soup = BeautifulSoup(html, "html.parser")
    root = soup.find(class_="mw-parser-output") or soup
    for comment in root.find_all(string=lambda t: isinstance(t, Comment)):
        comment.extract()  # e.g. MediaWiki's hidden "NewPP limit report"
    for note in root.select(".dablink"):
        holder = note.find_parent("dl") or note
        holder.decompose()  # hatnote: "For the similar trinket, see Dessicated Tentacle."
    for note in root.select("span.headnote"):
        if re.search(r"Main article:|See also:", note.get_text()):
            note.decompose()  # "[Glommer's Flower] Main article: Trade Inn." inside a paragraph
    for gallery in root.select("ul.gallery"):
        captions = gallery.select(".gallerytext")
        names = [clean_text(t.get_text(" ")) for t in captions]
        # only a gallery of linked things (creatures, items), not screenshot captions ("Sinkholes")
        if captions and all(t.find("a") for t in captions):
            p = soup.new_tag("p")
            p.string = ", ".join(n for n in names if n)  # a gallery of creatures/items: keep their names
            gallery.replace_with(p)
    for sel in REMOVE_SELECTORS:
        for el in root.select(sel):
            el.decompose()
    for h in root.find_all(["h1", "h2", "h3", "h4", "h5", "h6"]):
        for img in h.find_all("img"):
            img.decompose()
    # Icons carry meaning here (recipe ingredients, infobox labels like Health/Damage),
    # so replace each image with its name instead of dropping it.
    # First decide every icon's name and whether the text right beside it already says it
    # ("[Winter's Feast icon] Winter's Feast", "Veggie [Veggie icon]"), judged on the untouched page.
    # The interactive hits-to-kill tables are read from their own HTML (icons, hidden columns) before
    # anything else touches them, and left as a marker for walk() to write out.
    hits_tables: dict[str, list[str]] = {}
    for table in root.select("table.weapon-hits-dst-container"):
        key = str(len(hits_tables))
        hits_tables[key] = hits_to_kill_lines(table)
        marker = soup.new_tag("hits-table")
        marker["data-key"] = key
        table.replace_with(marker)
    # An infobox titled with half of a two-name page ("Moose" on Moose/Goose) gets the page's full name.
    title = root.select_one("aside.portable-infobox .pi-title")
    if title is not None and "/" in page and clean_text(title.get_text(" ")) in page.split("/"):
        title.string = page
    # A link followed directly by letters is one word: "<a>Drumstick</a>s" -> "Drumsticks", not "Drumstick s".
    for a in root.find_all("a"):
        nxt = a.next_sibling
        m = re.match(r"(?:[a-z]+|-[a-z]+(?:-[a-z]+)*)(?![\w-])", str(nxt)) if isinstance(nxt, NavigableString) else None
        last = a.contents[-1] if a.contents else None
        if m and isinstance(last, NavigableString) and re.search(r"[A-Za-z]$", last):
            last.replace_with(str(last) + m.group())  # one string, or get_text(" ") splits it again
            nxt.replace_with(str(nxt)[m.end():])
    # "Exclusive to: [RoG icon] [DST icon]" banner: says which games have the page, which in a DST
    # corpus tells nothing (plus hidden text). Remove it up to its line break; text after it stays.
    for i in root.find_all("i", string=re.compile(r"^\s*Exclusive to:\s*$")):
        for sib in list(i.next_siblings):
            done = isinstance(sib, Tag) and sib.name == "br"
            sib.extract()
            if done:
                break
        i.decompose()
    # A mob's Diet lists each food type as "Meat [Meats icon]": the icon names only repeat the text.
    for img in root.select('.pi-data[data-source="diet"] img'):
        img.decompose()
    # Food type "Veggie [Vegetables icon]", burn time "[Fuel icon] 15 sec": the icons only repeat the label.
    for img in root.select('.pi-data[data-source="foodType"] img, .pi-data[data-source="burnTime"] img'):
        img.decompose()
    # Food value "Seed [Birchnuts icon]": the text names the value, the icon is the item itself.
    # ("[Decoration Value icon] × 1" has no text, so its icon stays.)
    for value in root.select('.pi-data[data-source="foodValue"] .pi-data-value'):
        if re.sub(r"[×x\d.\s]", "", value.get_text()):
            for img in value.find_all("img"):
                img.decompose()
    if page in GAME_ICON_PAGES:
        mark_game_icons(root)
    renames = PAGE_ICON_NAMES.get(page, {})
    for img in root.find_all("img"):
        alt = re.sub(r"\.(png|gif)$", "", img.get("alt") or "")
        if alt in renames and img.find_parent("a") is not None:
            img.find_parent("a")["title"] = renames[alt]
    icons = [(img, icon_name(img)) for img in root.find_all("img")]
    repeats = {id(img) for img, name in icons if name and repeats_neighbour(img, name)}
    # Table cells list items as a row of icons with nothing between them ("[Rocks][Egg][Dentures]"),
    # or one per line; put commas between them.
    listed = {id(img) for img, name in icons if name and id(img) not in repeats and icon_before_icon(img)}
    for img, name in icons:
        if id(img) in repeats:
            img.decompose()
            continue
        field = img.find_parent(class_="pi-data")
        if field is not None and field.get("data-source") == "filter":
            # an infobox's crafting-menu tabs: "Structures Filter" -> "Structures"
            img.replace_with(f" {re.sub(r' Filter$', '', name)}{FILTER_SEPARATOR} ")
            continue
        if not name or re.search(r"button|variant|filter", name, re.I):
            img.decompose()
        else:
            img.replace_with(f" {name}, " if id(img) in listed else f" {name} ")
    for br in root.select("td br"):
        if br.find_parent("aside") is not None:
            continue  # infobox cells keep their <br>: stat_value splits on it
        before = clean_text("".join(
            x.get_text(" ") if isinstance(x, Tag) else str(x) for x in reversed(list(br.previous_siblings))))
        after = clean_text("".join(x.get_text(" ") if isinstance(x, Tag) else str(x) for x in br.next_siblings))
        br.replace_with(", " if before and after and not before.endswith((",", ".", ":", ";")) else " ")

    fold_recipe_into_infobox(root)
    end_lines_as_sentences(root)
    title = root.select_one("aside.portable-infobox .pi-title")
    product = clean_text(title.get_text(" ")) if title else ""  # what this page's recipes make

    paragraphs: list[str] = []
    state = {"skip": False, "heading": None}

    def emit(text: str):
        text = text.strip()
        if not text or state["skip"]:
            return
        if state["heading"]:
            text = f"{state['heading']}\n{text}"  # keep heading attached to its first paragraph
            state["heading"] = None
        paragraphs.append(text)

    def walk(el):
        for child in el.children:
            if isinstance(child, NavigableString):
                t = clean_text(str(child))
                if t and child.parent is root:
                    emit(t)
                continue
            if not isinstance(child, Tag):
                continue
            h = heading_info(child)
            if h:
                level, text = h
                if level == 2:
                    t = text.lower()
                    state["skip"] = t in DROP_SECTIONS or any(t.startswith(d) for d in DROP_SECTIONS)
                elif state["skip"]:
                    continue
                if not state["skip"] and text:
                    paragraphs.append(f"{'#' * level} {text}")
                state["heading"] = None
                state["section"] = text
                continue
            if state["skip"]:
                continue
            name = child.name
            classes = child.get("class") or []
            if any("tabber" in c and "__" not in c for c in classes):
                panels = tabber_panels(child)
                dst = [(l, p) for l, p in panels if is_dst_label(l)]
                for label, panel in (dst or panels):
                    if label and not dst:
                        state["heading"] = f"[{label}]"
                    walk(panel)
                if not panels:
                    walk(child)
                continue
            if name in ("p", "pre"):
                text = re.sub(r"(?<= )x(?=\d)", "×", clean_text(child.get_text(" ")))  # "Meat x6" -> "Meat ×6", as in the infobox
                emit(format_attack_stats(text) or format_stat_box(text) or text)  # a <pre> is a stat box or a formula
            elif name in ("ul", "ol"):
                items = [list_item_text(li) for li in child.find_all("li", recursive=False)]
                emit("\n".join(f"- {i}" for i in items if i))
            elif name == "dl":
                dts = child.find_all("dt", recursive=False)
                if child.find("table") is not None:  # an indented table (Wilson's beard stages)
                    for dd in child.find_all("dd", recursive=False):
                        walk(dd)
                elif dts:  # "Foods with meat value of 0.5" + a row of icons: one "label: items" line each
                    lines = []
                    for dt in dts:
                        dd = dt.find_next_sibling(["dt", "dd"])
                        label = clean_text(dt.get_text(" ")).rstrip(":")
                        items = clean_text(dd.get_text(" ")).strip(" ,") if dd is not None and dd.name == "dd" else ""
                        lines.append(f"{label}: {items}" if items else label)
                    emit("\n".join(lines))
                else:
                    emit(clean_text(child.get_text(" ")))
            elif name == "table" and "recipe" in classes:
                # Examples: what to put in the pot (agreed on Meatballs). Elsewhere (Usage, crafting
                # lists): one line per thing it makes (agreed on the food batch).
                if child.get("data-done"):
                    continue  # already written as part of the run of recipe tables before it
                run, nxt = [child], child.next_sibling
                while nxt is not None and (
                    (isinstance(nxt, NavigableString) and not nxt.strip())
                    or (isinstance(nxt, Tag) and nxt.name == "table" and "recipe" in (nxt.get("class") or []))
                ):
                    if isinstance(nxt, Tag):
                        nxt["data-done"] = "1"
                        run.append(nxt)
                    nxt = nxt.next_sibling
                rows = [t.find("tr") for t in run]
                if state.get("section") == "Examples":
                    emit("\n".join(f"- {recipe_example(tr, product)}" for tr in rows if tr is not None))
                else:
                    lines = [f"- {recipe_usage_line(tr)}" for tr in rows if tr is not None]
                    for i in range(0, len(lines), TABLE_ROWS_PER_CHUNK):
                        emit("\n".join(lines[i:i + TABLE_ROWS_PER_CHUNK]))
            elif name == "hits-table":
                header, *rows = hits_tables.get(child.get("data-key"), [""])
                for i in range(0, len(rows), TABLE_ROWS_PER_CHUNK):
                    emit("\n".join([header] + rows[i:i + TABLE_ROWS_PER_CHUNK]))  # header repeated per part
            elif name == "table":
                if is_hits_to_kill_table(child):
                    continue
                tribute = tribute_lines(child)
                if tribute:
                    emit("\n".join(tribute))
                    continue
                lines = table_to_lines(child)
                groups, cur = [], []
                for line in lines:
                    if cur and (len(cur) >= TABLE_ROWS_PER_CHUNK or sum(map(len, cur)) + len(line) > TABLE_CHARS_PER_CHUNK):
                        groups.append(cur); cur = []
                    cur.append(line)
                if cur:
                    groups.append(cur)
                for group in groups:
                    emit("\n".join(group))
            elif name == "aside" and any("portable-infobox" in c for c in classes):
                emit("\n".join(portable_infobox_lines(child)))
            elif name in ("div", "section", "span", "center", "blockquote"):
                walk(child)
            # anything else (images, etc.) is dropped

    walk(root)

    # Drop character examine quotes. They appear as "quote" + "–Name" pairs at the top of pages,
    # sometimes in one paragraph, sometimes split across two.
    kept = []
    for i, p in enumerate(paragraphs):
        if is_heading(p):
            kept.append(p)
            continue
        lines = [l for l in p.split("\n") if not is_quote_noise(l)]
        p = "\n".join(lines).strip()
        nxt = paragraphs[i + 1] if i + 1 < len(paragraphs) else ""
        if not p:
            continue
        if len(p) < 200 and "\n" not in p and nxt and QUOTE_LINE.match(nxt.split("\n")[0]):
            continue  # this paragraph is the quote whose attribution comes next (a quote is one line; an infobox isn't)
        if len(p) < 200 and re.search(r"[–—]\s*[A-Z][\w\-' ]{1,30}(,[^.]*)?$", p):
            continue  # quote and "–Name" in one paragraph
        kept.append(p)

    # drop duplicates (tabbers can repeat content) while keeping order
    seen, out = set(), []
    for p in kept:
        if is_heading(p):
            out.append(p)
        elif p not in seen:
            seen.add(p)
            out.append(p)
    # drop headings whose section ended up empty (next item is a heading of the same or higher level)
    final = []
    for i, p in enumerate(out):
        if is_heading(p):
            nxt = next((q for q in out[i + 1:]), None)
            if nxt is None or (is_heading(nxt) and heading_level(nxt) <= heading_level(p)):
                continue
        final.append(p)
    return final


# ---------- main ----------

def fetch_one(title: str) -> dict | None:
    # wiki.gg uses "<Title>/DST" (e.g. Pig/DST, Pig King/DST). The old Fandom wiki used
    # "<Title>/Don't Starve Together"; it's tried second in case some pages kept that name.
    for candidate in (f"{title}/DST", f"{title}/Don't Starve Together", title):
        parsed = api_parse(candidate)
        if parsed is None:
            continue
        resolved = parsed["title"]
        if candidate == title and resolved != title and "/" not in resolved:
            # e.g. "Spoilage" redirects to "Food": use "Food/DST" if it exists
            for dst in (f"{resolved}/DST", f"{resolved}/Don't Starve Together"):
                dst_parsed = api_parse(dst)
                if dst_parsed is not None:
                    return {"requested": title, "used": dst_parsed["title"], "parse": dst_parsed}
        return {"requested": title, "used": resolved, "parse": parsed}
    return None


def cache_path(title: str) -> Path:
    return RAW / f"{slug(title)}.json"


def load_or_fetch(title: str, refresh: bool) -> tuple[dict | None, str]:
    """fetch_one(), but answered from raw/ when the title is already cached.
    Returns (result, where it came from). A title the wiki doesn't have is cached as missing too."""
    path = cache_path(title)
    if path.exists() and not refresh:
        cached = json.loads(path.read_text(encoding="utf-8"))
        return (None if cached.get("missing") else cached), "cached"
    result = fetch_one(title)
    entry = result or {"requested": title, "missing": True}
    entry["fetched_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    path.write_text(json.dumps(entry, ensure_ascii=False), encoding="utf-8")
    return (entry if result else None), "fetched"


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--refresh", action="store_true", help="re-fetch every page instead of using the raw cache")
    args = parser.parse_args()

    clashes = [s for s, n in Counter(slug(t) for t in PAGES).items() if n > 1]
    assert not clashes, f"titles in PAGES that map to the same file name: {clashes}"
    RAW.mkdir(parents=True, exist_ok=True)
    docs = OUT / "docs"
    docs.mkdir(parents=True, exist_ok=True)
    for old in docs.glob("*.txt"):  # start clean so pages dropped from PAGES don't linger
        old.unlink()
    manifest, missing, seen_pages, pages = [], [], set(), []

    for i, title in enumerate(PAGES, 1):
        print(f"[{i}/{len(PAGES)}] {title} ... ", end="", flush=True)
        result, origin = load_or_fetch(title, args.refresh)
        if result is None:
            print(f"MISSING ({origin})")
            missing.append(title)
            continue
        used = result["used"]
        if used in seen_pages:
            print(f"duplicate of {used}, skipped")
            continue
        seen_pages.add(used)

        page = used
        for suffix in DST_SUFFIXES:
            page = page.removesuffix(suffix)
        paragraphs = apply_page_edits(html_to_paragraphs(result["parse"]["text"], page), page)
        display = title if used.endswith(DST_SUFFIXES) else used
        filename = slug(used) + ".txt"
        pages.append((filename, display, paragraphs))

        manifest.append({
            "doc_id": slug(used),
            "file": f"docs/{filename}",
            "requested_title": title,
            "wiki_page": used,
            "url": WIKI + urllib.parse.quote(used.replace(" ", "_")),
            "revid": result["parse"]["revid"],
            "fetched_at": result["fetched_at"],
        })
        print(f"ok, {origin} ({used}, rev {result['parse']['revid']})")

    # Boilerplate (recipe galleries, guide link lists) repeats across pages; drop any paragraph
    # that appears on BOILERPLATE_MIN_PAGES or more pages.
    counts = Counter(p for _, _, paras in pages for p in set(paras) if not is_heading(p))
    boilerplate = {p for p, c in counts.items() if c >= BOILERPLATE_MIN_PAGES}
    chars = {}
    for filename, display, paras in pages:
        kept = [p for p in paras if p not in boilerplate]
        body = f"{display} (Don't Starve Together)\n\n" + "\n\n".join(kept) + "\n"
        (docs / filename).write_text(body, encoding="utf-8")
        chars[filename] = len(body)
    for m in manifest:
        m["chars"] = chars[Path(m["file"]).name]
    print(f"\nRemoved {len(boilerplate)} boilerplate paragraphs repeated on {BOILERPLATE_MIN_PAGES}+ pages")

    (OUT / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    (OUT / "missing.txt").write_text("\n".join(missing) + ("\n" if missing else ""), encoding="utf-8")

    lines = [
        "# Attribution",
        "",
        "Text in `docs/` is adapted from the Don't Starve Wiki (https://dontstarve.wiki.gg),",
        "licensed under Creative Commons Attribution-ShareAlike 4.0",
        "(https://creativecommons.org/licenses/by-sa/4.0/). It was converted to plain text and",
        "sections such as quotes and galleries were removed. This adapted text is released",
        "under the same license.",
        "",
        f"Fetched: {max(m['fetched_at'] for m in manifest)} (latest page; per-page times are in manifest.json)",
        "",
        "| Page | Revision | URL |",
        "|---|---|---|",
    ]
    for m in manifest:
        lines.append(f"| {m['wiki_page']} | {m['revid']} | {m['url']}?oldid={m['revid']} |")
    (OUT / "ATTRIBUTION.md").write_text("\n".join(lines) + "\n", encoding="utf-8")

    print(f"\nSaved {len(manifest)} pages to {docs}")
    if missing:
        print(f"{len(missing)} titles not found (see {OUT/'missing.txt'}): {', '.join(missing)}")


if __name__ == "__main__":
    main()
