"""HanaMedia Skill Quality Benchmark Engine — 200 Real Domain Prompts (10 Categories × 20).

Compares Legacy HanaMedia prompt style vs Skill Engine V3.0 / Prompt Engineering V4.0
across all 10 required categories using the 100-point Prompt Quality Evaluator.
Reports honest, reproducible metrics (rubric scores, issue count, latency, token estimate)
without claiming unverified video generation success probability.
"""
from __future__ import annotations

import time
from typing import Any

from .prompt_engine import PromptEngineeringEngine, PromptEvaluator, RUBRIC_DISCLAIMER

BENCHMARK_CATEGORIES: tuple[str, ...] = (
    "wildlife",
    "engineering_documentary",
    "cinematic_storytelling",
    "human_character",
    "mechanical_movement",
    "multi_shot",
    "image_to_video",
    "continuity",
    "camera_movement",
    "complex_action",
)

# 20 distinct real-world scenarios per category = 200 benchmark prompts
_CATEGORY_SEEDS: dict[str, list[tuple[str, str, str, str]]] = {
    "wildlife": [
        ("adult snow leopard", "steep Himalayan granite ridge", "crouches behind a boulder then sprints left to right after a blue sheep", "cold golden hour"),
        ("African lioness", "dry savanna tall grass", "stalks low and bursts forward as dust rises under its paws", "late afternoon sunlight"),
        ("golden eagle", "narrow alpine canyon", "folds its wings and dives steeply toward a fleeing marmot", "crisp morning daylight"),
        ("grizzly bear", "fast glacial river rapids", "lunges downward with both front paws to pin a leaping salmon", "overcast soft lighting"),
        ("polar bear mother and two cubs", "cracked Arctic sea ice", "steps carefully across a narrow ice bridge left to right", "pale blue hour light"),
        ("cheetah", "open dusty plain", "banks sharply at high speed chasing a zigzagging gazelle", "hard midday sun"),
        ("red fox", "deep winter snowfield", "pauses with ears forward and leaps cleanly nose-first into the snow", "warm sunrise light"),
        ("humpback whale", "dark North Pacific swell", "breaches upward through foamy water and crashes back in heavy spray", "dramatic backlight"),
        ("two bighorn rams", "narrow desert cliff ledge", "rear up and slam horns together sending dust into the air", "afternoon side lighting"),
        ("pack of gray wolves", "pine forest clearing in winter", "trots single-file through knee-deep snow toward the ridge", "soft winter daylight"),
        ("king cobra", "mossy rainforest floor", "raises its hood and strikes forward past a scattering bush rat", "dappled forest canopy light"),
        ("orca pod", "icy fjord channel", "surfaces synchronously pushing a bow wave toward an ice floe", "cool overcast daylight"),
        ("peregrine falcon", "coastal sea cliff", "sweeps across updrafts and locks onto a flock of starlings", "bright coastal daylight"),
        ("african elephant mother and calf", "muddy riverbank", "sprays water across her back while the calf leans against her leg", "golden hour backlighting"),
        ("Bengal tiger", "misty mangrove creek", "glides silently into shallow water sending concentric ripples outward", "early morning volumetric light"),
        ("snowy owl", "tundra ridge", "lifts silently off a rocky perch wings beating smoothly left to right", "soft pale twilight"),
        ("mountain goat mother and kid", "sheer limestone cliff", "picks a narrow foothold and climbs steadily upslope", "clear alpine daylight"),
        ("hippopotamus bull", "turbid river bend", "erupts through the surface jaws wide scattering muddy spray", "warm sunset rim light"),
        ("pallas cat", "narrow rocky crevice", "sprints low across gravel and ducks beneath an overhanging boulder", "crisp morning light"),
        ("komodo dragon", "volcanic black-sand beach", "swings its heavy head left to right flicking its forked tongue", "hard tropical daylight"),
    ],
    "engineering_documentary": [
        ("tunnel boring machine cutterhead", "underground rock cavern", "rotates steadily grinding basalt while water jets suppress dust", "practical industrial work lights"),
        ("high-altitude reconnaissance aircraft", "stratosphere cloud deck", "glides smoothly left to right leaving thin condensation trails", "bright high-altitude sunlight"),
        ("offshore wind turbine blade", "North Sea installation vessel", "hoists slowly upward by crane cables as deck crew guides tag lines", "cool overcast maritime light"),
        ("cargo container gantry crane", "busy deep-water port terminal", "lifts a steel shipping container and tracks horizontally onto a railcar", "golden hour harbor light"),
        ("hydroelectric spillway gates", "concrete dam wall", "opens incrementally releasing a roaring wall of white water", "clear morning daylight"),
        ("rocket first-stage booster", "coastal landing pad", "descends vertically on a bright plume extending four landing legs", "dramatic sunset backlight"),
        ("suspension bridge main cable spinner", "tower catwalk above misty river", "glides across steel strands laying fresh galvanized wire", "soft morning mist lighting"),
        ("automated car assembly robots", "modern automotive factory floor", "swings synchronized welding arms sending controlled orange sparks", "high-key industrial LED lighting"),
        ("deep-sea ROV submersible", "dark abyssal seabed", "illuminates a hydrothermal vent and extends its manipulator arm", "practical spotlight volumetric lighting"),
        ("high-speed maglev train", "elevated viaduct curve", "sweeps left to right at extreme speed bending roadside grass in its wake", "crisp afternoon daylight"),
        ("solar thermal mirror array", "arid desert basin", "tilts gently in unison reflecting bright beams toward the central tower", "hard desert sunlight"),
        ("cryogenic liquid oxygen valve", "launch pad propellant manifold", "vents white frost vapor as pressure gauges settle steadily", "blue hour practical floodlights"),
        ("heavy icebreaker hull", "thick Baltic sea ice", "rides up onto solid ice and crushes slabs aside throwing frozen spray", "low Arctic sun"),
        ("semiconductor cleanroom wafer arm", "yellow-lit fabrication bay", "picks a gleaming silicon wafer and slides it precisely into a scanner", "clean practical laboratory lighting"),
        ("tower crane operator cab", "skyline construction site", "slews smoothly right lowering a steel I-beam onto Waiting bolts", "warm late afternoon sun"),
        ("underground metro station shield", "concrete lined tunnel", "locks precast concrete ring segments cleanly into place", "cool industrial tunnel lighting"),
        ("commercial jet turbofan test stand", "acoustic engine bay", "spools up rapidly pulling visible misty vortex into the intake", "bright diffused hangar light"),
        ("geothermal steam separator", "volcanic valley power plant", "releases controlled white steam plumes into cold mountain air", "golden hour side lighting"),
        ("autonomous mining haul truck", "terraced open-pit quarry", "climbs a switchback haul road raising pale gravel dust behind tires", "natural daylight"),
        ("bridge demolition controlled charges", "steel truss river crossing", "detonates sequentially dropping the center span cleanly into water", "overcast documentary daylight"),
    ],
    "cinematic_storytelling": [
        ("lone lighthouse keeper", "stormy stone parapet", "lifts an oil lantern against wind-driven rain scanning the dark horizon", "blue hour practical lantern light"),
        ("elderly watchmaker", "cluttered wooden workbench", "leans forward with brass tweezers placing a tiny balance wheel", "warm desk lamp practical lighting"),
        ("young courier on bicycle", "rain-slicked neon alleyway", "leans tightly around a corner splashing puddles under glowing signs", "night neon rim lighting"),
        ("astronaut in orbital cupola", "quiet space station window", "drifts forward placing a gloved hand near the glass as Earth rotates", "cool rim light from Earth glow"),
        ("violinist on empty theater stage", "dusty spotlight beam", "draws her bow slowly across strings as fine dust floats in air", "dramatic low-key volumetric lighting"),
        ("weathered sailor", "creaking wooden trawler deck", "hauls a wet hemp line hand over hand while sea spray lashes rails", "stormy overcast backlighting"),
        ("calligrapher in quiet courtyard", "paper-lined timber table", "dips an ink brush and sweeps one steady vertical stroke across parchment", "soft morning side lighting"),
        ("desert nomad leading camel", "tall wind-sculpted sand dune", "crests the sharp ridge moving left to right against rippling sand", "golden hour backlighting"),
        ("firefighter in smoky stairwell", "dim concrete corridor", "pushes open a heavy steel door sweeping a flashlight beam through haze", "volumetric practical flashlight"),
        ("chef in bustling open kitchen", "glowing copper stove line", "tosses sliced vegetables in a hot pan sending brief flame upward", "warm practical kitchen lighting"),
        ("train conductor on misty platform", "vintage iron railway station", "checks his pocket watch and raises a green signal lamp toward the locomotive", "soft early morning fog light"),
        ("archeologist brushing limestone", "sunlit sandstone excavation trench", "sweeps fine dust away revealing carved ancient glyphs", "warm raking side sunlight"),
        ("mountain rescuer clipping carabiner", "windswept snow cornice", "tests the rope tension and steps smoothly backward over the drop", "crisp high-altitude daylight"),
        ("piano tuner pressing single key", "sun-drenched empty conservatory", "listens intently adjusting a steel tuning hammer on the pinblock", "soft window natural daylight"),
        ("blacksmith pulling glowing bar", "dark stone forge", "strikes red-hot steel with a steady hammer scattering bright sparks", "low-key practical firelight"),
        ("botanist examining rare orchid", "humid glass greenhouse", "tilts a magnifying lens as condensation drips gently down glass panes", "diffused morning sunlight"),
        ("pilot inside dim cockpit", "cloud-filled night sky", "adjusts throttle levers forward as green instrument dials illuminate his visor", "low-key practical cockpit lighting"),
        ("tailor cutting wool cloth", "quiet heritage workshop", "guides heavy brass shears straight along a chalk line on dark fabric", "soft warm side lighting"),
        ("diver descending beside kelp", "sunlit emerald ocean", "kicks steadily downward through swaying kelp blades and rising bubbles", "volumetric underwater sunbeams"),
        ("sculptor chiseling white marble", "dusty sunlit studio", "taps mallet cleanly sending fine marble chips spinning into sunbeams", "hard window side light"),
    ],
    "human_character": [
        ("architect in navy blazer", "modern glass office", "unrolls a paper blueprint across the oak table and points firmly to the foundation", "soft window daylight"),
        ("pediatrician in white coat", "bright clinic corridor", "walks briskly left to right checking a clipboard and pausing at room four", "high-key soft lighting"),
        ("marathon runner in blue singlet", "misty city bridge", "strides forward rhythmically exhaling visible breath in cool dawn air", "early morning golden hour"),
        ("ceramic potter in canvas apron", "warm sunlit studio", "centers wet clay on a spinning wheel raising smooth symmetrical walls", "natural side lighting"),
        ("marine biologist on research deck", "rolling ocean vessel", "lifts a water sampling bottle and seals the cap against sea breeze", "natural maritime daylight"),
        ("orchestra conductor in black tails", "concert hall podium", "raises both hands smoothly cueing the string section with sharp precision", "warm stage overhead lighting"),
        ("farmer checking ripe wheat", "wide sunlit prairie", "walks slowly through golden stalks rubbing a grain head between palms", "golden hour backlighting"),
        ("barista pouring steamed milk", "cozy neighborhood cafe", "tilts a stainless pitcher steadily forming a clean leaf pattern in espresso", "warm practical pendant lighting"),
        ("chess grandmaster in wool sweater", "quiet tournament hall", "reaches forward deliberately moving a wooden knight and tapping the clock", "soft diffused overhead light"),
        ("flight mechanic in high-vis vest", "rainy airport tarmac", "signals left and right with illuminated wands guiding an arriving jet", "blue hour practical tarmac lights"),
        ("park ranger with binoculars", "high pine overlook", "raises binoculars steadily scanning the distant valley floor", "crisp natural morning daylight"),
        ("librarian shelving leather volumes", "tall wooden archive aisle", "slides a heavy book neatly into place and steps down the rolling ladder", "warm practical sconce light"),
        ("rock climber chalking fingertips", "vertical granite wall", "reaches upward gripping a narrow crimp hold and pulls smoothly higher", "bright afternoon side light"),
        ("tailored journalist with notebook", "busy rainy transit plaza", "steps aside under an awning jotting notes as commuters pass behind", "overcast natural city light"),
        ("geologist tapping basalt core", "rocky canyon floor", "strikes a small rock hammer cleanly and inspects the freshly split surface", "natural daylight"),
        ("ballet dancer adjusting ribbon", "sunlit wooden rehearsal room", "ties her satin pointe shoe and rises smoothly onto relevé", "soft window backlighting"),
        ("carpenter planing cedar plank", "sawdust-dusted timber shop", "pushes a hand plane smoothly forward curling a thin ribbon of wood", "warm workshop side lighting"),
        ("beekeeper lifting honey frame", "flowering meadow apiary", "raises a wooden comb slowly while bees drift calmly in sunlight", "warm natural daylight"),
        ("veterinarian checking foal leg", "quiet timber barn", "kneels steadily gently palpating the colt's front cannon bone", "soft barn door side light"),
        ("mountaineer brewing hot tea", "alpine tent vestibule", "pours steaming water into a tin mug as wind ripples the nylon flap", "cold blue hour twilight"),
    ],
    "mechanical_movement": [
        ("exposed Swiss tourbillon escapement", "macro dark horology bench", "rotates rhythmically ticking gear teeth in crisp synchronized sequence", "soft directional studio lighting"),
        ("industrial hydraulic press", "heavy steel stamping bay", "descends smoothly compressing a glowing alloy billet with controlled steam", "practical industrial lighting"),
        ("locomotive steel connecting rods", "misty iron rail yard", "pistons drive forward rotating massive spoked wheels left to right", "morning side lighting"),
        ("CNC five-axis milling spindle", "enclosed metalworking bay", "carves an aluminum turbine impeller spraying cool white coolant streams", "high-key practical machine lighting"),
        ("drawbridge counterweights and gears", "riverfront control tower", "meshed bronze gears turn steadily raising twin steel road decks upward", "clear afternoon daylight"),
        ("vintage printing press rollers", "ink-scented printshop", "feeds crisp cream paper sheets cleanly beneath inked cylindrical drums", "warm practical overhead light"),
        ("wind-up brass metronome", "polished mahogany piano top", "pendulum swings steadily left and right marking exact tempo beats", "soft window natural light"),
        ("automated bottling conveyor", "stainless beverage line", "glass bottles glide left to right stopping precisely under rotary cappers", "clean high-key factory lighting"),
        ("excavator hydraulic boom", "wet red-clay trench", "piston extends driving steel bucket teeth cleanly into the earth bank", "natural overcast daylight"),
        ("ship bow thruster propeller", "dry-dock steel hull", "spins up smoothly in dry-test sequence blades pitching in unison", "hard work floodlights"),
        ("elevator hoist traction sheave", "rooftop machine room", "steel cables track steadily over grooved cast-iron pulleys", "practical machine-room lighting"),
        ("sewing machine presser foot", "bright garment atelier", "needle punches rhythmically feeding dark denim smoothly forward", "soft focused task lighting"),
        ("telescopic crane lattice boom", "windy coastal yard", "hydraulic rams extend raising the steel boom at steady controlled speed", "clear daylight"),
        ("planetary gearbox cutaway", "clean engineering test bench", "sun gear spins driving three planet gears smoothly around the outer ring", "soft studio key light"),
        ("automated warehouse shuttle", "tall logistics racking aisle", "glides smoothly along steel rails lifting a loaded pallet cleanly", "high-key warehouse lighting"),
        ("bicycle rear derailleur", "bright repair stand", "shifts chain cleanly upward across steel cassette cogs as wheel spins", "soft studio side lighting"),
        ("observatory dome shutter", "high mountain peak at dusk", "splits smoothly apart revealing the dark steel telescope tube beneath", "blue hour twilight"),
        ("diesel marine crankshaft", "ship engine room", "rotates smoothly throwing fine oil mist inside the inspection housing", "warm practical engine lights"),
        ("coffee roaster cooling tray", "artisan roastery floor", "rotating steel paddles sweep freshly roasted dark beans in even circles", "warm practical daylight"),
        ("aircraft landing gear assembly", "hangar jack test stand", "retracts smoothly upward folding hydraulic struts into the wheel well", "bright diffused hangar lighting"),
    ],
    "multi_shot": [
        ("alpine rescue helicopter", "snowy mountain valley", "approaches ridge smoothly before cutting to crew preparing hoist cable", "crisp morning daylight"),
        ("sailor hoisting mainsail", "rolling coastal waters", "pulls halyard taut as canvas fills against rising wind", "golden hour backlighting"),
        ("chef plating ramen", "steaming noodle bar", "ladles rich broth cleanly then places sliced chashu with steel tongs", "warm practical lighting"),
        ("scientist loading microscope slide", "quiet bio lab", "clicks slide into stage clamps and rotates turret lens into focus", "clean high-key lab light"),
        ("street photographer raising rangefinder", "crowded Tokyo crosswalk", "frames a passing cyclist and presses the shutter smoothly", "late afternoon urban light"),
        ("snow leopard descending cliff", "rocky mountain trail", "leaps across a narrow gap and lands softly on snow-covered ledge", "cold golden hour light"),
        ("drone operator launching quadcopter", "coastal headland", "lifts aircraft off flat stone as rotors spin up smoothly", "clear sunrise lighting"),
        ("woodworker clamping oak chair", "warm carpentry bench", "tightens steel bar clamp aligning mortise joint cleanly", "natural window daylight"),
        ("train departing rural platform", "autumn hillside station", "wheels accelerate smoothly left to right scattering fallen leaves", "soft overcast afternoon"),
        ("potter glazing stoneware bowl", "quiet ceramic studio", "dips vessel cleanly into matte cobalt glaze and lifts smoothly", "soft natural side light"),
        ("mechanic torquing wheel lugs", "bright pit lane garage", "seats impact socket sequentially tightening five steel lug nuts", "high-key garage lighting"),
        ("hiker crossing log bridge", "misty pine ravine", "steps steadily forward balancing trekking poles over rushing water", "diffused forest daylight"),
        ("glassblower shaping molten vase", "warm furnace workshop", "rotates blowpipe continuously rolling glowing glass across steel marver", "low-key furnace practical light"),
        ("barista tamping espresso grounds", "wooden espresso counter", "presses steel tamper evenly and locks portafilter into brew group", "warm cafe lighting"),
        ("rower pushing off timber dock", "glassy dawn lake", "dips twin carbon oars cleanly gliding forward through calm mist", "early sunrise backlighting"),
        ("firewood splitter operating wedge", "autumn forest clearing", "drives hydraulic wedge cleanly through seasoned oak log", "natural afternoon daylight"),
        ("tailor steaming wool lapel", "heritage menswear shop", "sweeps heavy iron gently as soft steam relaxes fabric creases", "warm side lighting"),
        ("astronomy student aiming refractor", "quiet desert mesa", "loosens altitude clamp and centers glowing crescent moon", "blue hour twilight"),
        ("beekeeper smoking hive entrance", "sunlit orchard edge", "puffs cool white smoke softly across wooden hive opening", "warm morning sunlight"),
        ("diver checking pressure gauge", "sunlit coral drop-off", "reads wrist console calmly and signals okay to dive partner", "volumetric underwater light"),
    ],
    "image_to_video": [
        ("mountaineer on snowy ridge", "high alpine crest", "raises ice axe slowly while wind blows snow mist across foreground", "cold morning light"),
        ("vintage red coupe parked by sea", "coastal cliff road", "gentle ocean spray drifts past while sunlight gleams along hood", "golden hour backlighting"),
        ("snow leopard perched on rock", "misty Himalayan ledge", "turns head smoothly right tail swaying gently as mist drifts behind", "cool overcast daylight"),
        ("steaming ceramic teacup", "dark walnut desk", "delicate wisps of steam curl upward through warm window sunbeams", "soft morning side light"),
        ("luxury titanium watch", "black slate pedestal", "light glides across sapphire crystal as second hand sweeps smoothly", "studio soft key with rim light"),
        ("lone fisherman on pier", "foggy morning harbor", "pulls wool collar higher while gentle harbor ripples reflect lantern", "blue hour practical light"),
        ("ancient oak tree in meadow", "rolling green valley", "breeze ripples across canopy leaves and tall grass sways gently", "warm late afternoon sun"),
        ("astronaut helmet visor", "dark orbital module", "subtle Earth reflection shifts slowly across curved glass visor", "cool blue rim lighting"),
        ("architectural concrete villa", "desert canyon overlook", "long afternoon shadows lengthen softly across still infinity pool", "golden hour sunlight"),
        ("classic steam locomotive", "mountain timber trestle", "plumes of white steam billow steadily upward into crisp morning air", "natural morning backlight"),
        ("handmade leather satchel", "sunlit wooden workbench", "soft dust motes float gently through raking light over stitched brass buckle", "warm window side light"),
        ("red fox sitting in snow", "quiet birch forest", "ears twitch toward camera right as fine snowflakes drift downward", "soft winter daylight"),
        ("neon ramen shop storefront", "rainy evening alley", "raindrops slide down glass window while steam rises from doorway", "night neon practical lighting"),
        ("sailing yacht anchored in cove", "turquoise Mediterranean bay", "hull rocks gently on small ripples as pennant flutters lightly", "bright natural daylight"),
        ("electric guitar on studio amp", "dim recording booth", "warm tube glow pulses subtly while dust drifts in spotlight", "low-key practical studio light"),
        ("ceramic vase with white lilies", "linen-draped breakfast table", "curtain shadow sways gently across petals in soft morning breeze", "soft natural daylight"),
        ("glacier ice cave interior", "deep blue ice cavern", "clear meltwater droplets fall slowly catching crystalline blue light", "diffused blue backlighting"),
        ("industrial turbine rotor", "clean engineering hangar", "blades begin a slow steady clockwise rotation catching overhead light", "high-key hangar lighting"),
        ("mountain cabin chimney", "snow-blanketed pine slope", "steady woodsmoke curls upward against deepening dusk sky", "blue hour warm window glow"),
        ("botanical greenhouse aisle", "glass iron conservatory", "warm sunbeams shift gently across damp fern fronds in light draft", "volumetric morning sunlight"),
    ],
    "continuity": [
        ("snow leopard exiting right", "granite mountain ledge", "continues moving left to right descending onto lower snow shelf", "cold golden hour"),
        ("pilot stepping from ladder", "concrete hangar apron", "walks left to right carrying flight helmet toward open cockpit", "soft morning daylight"),
        ("red fox trotting left to right", "birch snow trail", "enters from frame-left maintaining steady pace across frozen creek", "warm sunrise light"),
        ("engineer holding steel wrench", "turbine assembly deck", "steps smoothly forward applying wrench to the exact upper flange bolt", "high-key industrial light"),
        ("hiker in yellow shell jacket", "pine forest switchback", "continues climbing left to right as mist thickens along trail", "overcast soft lighting"),
        ("sailor gripping wet line", "tilting wooden deck", "pulls the same hemp rope hand over hand securing cleat firmly", "stormy overcast light"),
        ("chef lifting steaming wok", "open flame stove", "pours glossy noodles smoothly into the waiting ceramic bowl", "warm practical kitchen light"),
        ("wolf mother leading two pups", "snowy ridge path", "continues moving left to right glancing back once to check pups", "pale winter daylight"),
        ("cargo truck crossing bridge", "misty gorge roadway", "exits main span left to right onto concrete approach ramp", "early morning sunlight"),
        ("watchmaker holding brass tweezers", "oak horology bench", "lowers the same tiny gear smoothly into the open watch bridge", "warm desk lamp lighting"),
        ("diver gliding past coral wall", "sunlit blue reef", "continues kicking left to right tracking a green sea turtle", "volumetric underwater light"),
        ("blacksmith carrying glowing bar", "stone forge floor", "sets hot steel firmly onto anvil face and strikes with hammer", "low-key practical firelight"),
        ("runner crossing bridge midpoint", "city river overpass", "maintains steady left to right stride approaching far tower", "golden hour morning light"),
        ("excavator arm swinging right", "clay quarry bench", "dumps full bucket of clay smoothly into waiting haul truck bed", "natural daylight"),
        ("train pulling out of platform", "autumn valley station", "carriages roll smoothly left to right accelerating past signal box", "soft afternoon daylight"),
        ("botanist holding magnifying lens", "glass greenhouse table", "leans closer inspecting pollen grains on the same white orchid", "diffused morning light"),
        ("elephant calf walking beside mother", "muddy river slope", "climbs bank left to right staying close beneath mother's shoulder", "golden hour backlighting"),
        ("architect pointing at floorplan", "glass conference room", "traces structural load line with pencil across the same blueprint", "soft window daylight"),
        ("astronaut floating toward hatch", "narrow station corridor", "grips blue handrail pulling smoothly forward into cupola bay", "cool practical LED light"),
        ("carpenter guiding hand plane", "cedar workshop bench", "completes full pass left to right brushing curls off finished board", "warm side lighting"),
    ],
    "camera_movement": [
        ("desert canyon arch", "red sandstone valley", "slow smooth drone flyover gliding forward beneath stone span", "golden hour side light"),
        ("violinist mid-performance", "dim concert stage", "slow 20-degree orbit moving smoothly around bow and strings", "warm spotlight backlighting"),
        ("alpine freight train", "snowy mountain pass", "smooth parallel tracking shot matching locomotive speed left to right", "crisp morning daylight"),
        ("lone hiker on ridge", "vast misty mountain range", "smooth crane shot rising steadily upward revealing deep valley behind", "soft sunrise backlighting"),
        ("watchmaker's hands at work", "wooden horology desk", "gentle slow push-in toward tiny spinning balance wheel", "warm practical lamp light"),
        ("wolves running through snow", "open winter tundra", "low angle gimbal tracking shot gliding closely alongside the pack", "pale winter sunlight"),
        ("old stone library hall", "tall arched bookshelves", "steady dolly in moving straight down central wooden aisle", "soft window volumetric light"),
        ("rocket standing on coastal pad", "foggy dawn launch complex", "smooth vertical tilt upward from flame trench to nose fairing", "early blue hour floodlights"),
        ("coastal lighthouse cliff", "crashing Atlantic surf", "slow pull-back revealing full rocky headland and stormy sea", "overcast dramatic daylight"),
        ("espresso extraction close-up", "artisan coffee bar", "static, camera completely still capturing rich golden crema flow", "warm side practical light"),
        ("suspension bridge tower", "fog-draped river strait", "smooth jib shot sweeping gently upward past steel cables", "soft morning golden hour"),
        ("cyclist weaving down alley", "wet cobblestone street", "gentle handheld drift tracking smoothly behind rear wheel", "cool dusk practical lights"),
        ("snow leopard watching valley", "high rocky outcrop", "smooth rack focus shifting cleanly from foreground frost to leopard", "cold morning light"),
        ("classic car rounding hairpin", "coastal mountain road", "smooth panning shot pivoting left to right following vehicle cleanly", "late afternoon sunlight"),
        ("industrial robot welding seam", "bright automotive line", "steady trucking shot sliding horizontally parallel to chassis rail", "high-key factory lighting"),
        ("forest waterfall cascade", "mossy basalt gorge", "slow pedestal move descending vertically beside falling mist", "diffused green canopy light"),
        ("potter shaping clay vessel", "warm sunlit workbench", "gentle slow push-in focusing closely on fingers guiding clay rim", "natural window side light"),
        ("icebreaker bow splitting floe", "frozen Arctic strait", "wide tracking shot gliding smoothly ahead of crushing steel hull", "low golden Arctic sun"),
        ("chef slicing fresh herbs", "rustic oak counter", "top-down static, camera completely still showing crisp rhythmic knife work", "soft overhead daylight"),
        ("glider soaring along ridge", "sunlit alpine cloud deck", "smooth wing-level tracking shot gliding cleanly alongside cockpit", "bright high-altitude sunlight"),
    ],
    "complex_action": [
        ("snow leopard and blue sheep", "steep icy scree slope", "1. The leopard explodes forward from cover downhill. 2. The sheep leaps over a boulder kicking snow spray as the leopard banks hard behind it", "cold golden hour"),
        ("two bighorn rams", "dusty rocky ledge", "1. Both rams rear high and charge headlong at each other. 2. Horns crack together exploding dust while the larger ram shoves its rival backward", "afternoon side lighting"),
        ("firefighter breaching steel door", "smoke-filled hallway", "1. He swings a steel halligan bar forcing the latch open. 2. Heavy smoke rolls outward as he drops low sweeping his beam across the room", "volumetric practical light"),
        ("grizzly bear catching salmon", "foaming river waterfall", "1. The bear lunges forward jaws snapping on a mid-air salmon. 2. Water explodes around its shoulders as it clamps the fish and steps onto rock", "overcast natural daylight"),
        ("cheetah pursuing gazelle", "dry acacia savanna", "1. The cheetah accelerates left to right kicking up red dust plumes. 2. The gazelle cuts sharply right forcing the cheetah to whip its tail for balance", "late afternoon sunlight"),
        ("blacksmith forging glowing blade", "dim stone smithy", "1. He pulls white-hot steel from coals onto the anvil. 2. Three heavy hammer blows flatten the edge throwing bright arc of sparks", "low-key firelight"),
        ("rock climber catching dynamic dyno", "overhanging granite face", "1. She bends knees deeply and launches upward toward a high jug hold. 2. Her fingers latch cleanly as feet swing out then stabilize on rock", "crisp afternoon sun"),
        ("rescue swimmer dropping into swell", "choppy stormy ocean", "1. He leaps cleanly from helicopter skid into foaming waves. 2. He surfaces quickly swimming strongly left to right toward orange life raft", "stormy overcast light"),
        ("chef flambéing hot skillet", "busy restaurant line", "1. He pours amber brandy into the sizzling copper pan. 2. Bright golden flame leaps briefly upward as he tosses ingredients smoothly", "warm practical lighting"),
        ("golden eagle stooping on hare", "windy alpine meadow", "1. The eagle tucks wings diving steeply at extreme speed. 2. The hare bolts into thorny brush just as talons sweep past kicking grass", "bright morning daylight"),
        ("stunt cyclist clearing stone steps", "historic hillside square", "1. He pedals hard launching off the top landing. 2. Both tires touch down smoothly on the lower ramp rolling fast left to right", "late afternoon side light"),
        ("orca creating wave wash", "drifting Antarctic ice floe", "1. Two orcas swim side-by-side accelerating smoothly toward the floe. 2. They dive sharply beneath pushing a surging wave across the ice surface", "cool overcast daylight"),
        ("excavator lifting fallen boulder", "rainy mountain roadway", "1. Steel bucket curls tightly beneath the wet granite rock. 2. Hydraulic boom groans upward swinging the boulder cleanly off the asphalt", "overcast natural light"),
        ("two fencers exchanging riposte", "sunlit wooden gym", "1. The fencer on left lunges forward extending foil straight ahead. 2. The defender parries cleanly with metallic ring and steps in to counter", "soft window backlighting"),
        ("sailors reefing snapping jib", "heeling racing yacht", "1. Two crew members haul wet sheets rapidly against gusting spray. 2. The whipping sail flattens cleanly as the bow drives steady through swell", "bright coastal daylight"),
        ("wolf chasing elk across river", "shallow rocky mountain ford", "1. Both animals splash headlong through knee-deep water sending bright spray. 2. The elk drives onto the far gravel bank forcing the wolf to veer back", "golden hour backlighting"),
        ("glassblower transferring punty rod", "glowing hotshop floor", "1. Assistant touches molten glass tip accurately to the vessel base. 2. Master taps blowpipe free and lifts the glowing bowl smoothly into glory hole", "low-key practical furnace light"),
        ("skateboarder grinding concrete rail", "sunset urban plaza", "1. He pops cleanly upward landing metal trucks squarely on the rail. 2. Sparks faintly glint as he slides straight down and rolls away smoothly", "golden hour rim light"),
        ("kayaker running steep rapid", "foaming canyon river", "1. She drives paddle hard right angling the bow over a six-foot drop. 2. The kayak punches cleanly through whitewater emerging upright downstream", "crisp natural daylight"),
        ("mountain goat leaping chasm", "sheer rocky gorge", "1. The goat gathers hind legs tightly at the cliff lip. 2. It springs cleanly across the rocky gap landing sure-footed on the far narrow ledge", "clear alpine daylight"),
    ],
}


def build_benchmark_dataset() -> list[dict[str, Any]]:
    """Return 200 distinct benchmark scenarios (10 categories × 20 prompts)."""
    dataset: list[dict[str, Any]] = []
    idx = 1
    for cat in BENCHMARK_CATEGORIES:
        seeds = _CATEGORY_SEEDS[cat]
        model = "muse"
        mode = "image_to_video" if cat == "image_to_video" else "text_to_video"
        if cat in ("engineering_documentary", "camera_movement"):
            model = "veo"
        elif cat == "multi_shot":
            model = "seedance"
        elif cat == "mechanical_movement":
            model = "kling"
        for sub_idx, (subject, env, action, light) in enumerate(seeds, 1):
            # Legacy HanaMedia prompt (old noisy labeled / buzzword format)
            legacy_prompt = f"SCENE {sub_idx:03d} | Duration 8 seconds | ENVIRONMENT: {env} | SUBJECT: {subject} | ACTION: {action} | epic cinematic 8K ultra realistic masterpiece dramatic movement."
            # Clean V4.0 structured input brief
            scene_brief = {
                "prompt": f"{subject} in {env}, {action}.",
                "subject": subject,
                "environment": env,
                "lighting": light,
                "shot_size": "Medium Wide Shot" if cat in ("wildlife", "complex_action") else "Medium Shot",
                "camera_angle": "Low Angle" if cat in ("complex_action", "engineering_documentary") else "Eye-level",
                "camera_movement": "gentle slow push-in" if mode == "image_to_video" else "smooth gimbal tracking shot",
                "duration": 8,
                "aspect": "16:9",
            }
            dataset.append({
                "id": f"BM-{idx:03d}",
                "category": cat,
                "model": model,
                "mode": mode,
                "legacy_prompt": legacy_prompt,
                "scene_brief": scene_brief,
            })
            idx += 1
    return dataset


def run_skill_benchmark(limit_per_category: int = 20) -> dict[str, Any]:
    """Run reproducible Before (Legacy) vs After (V3.0/V4.0) benchmark across up to 200 prompts."""
    started = time.perf_counter()
    dataset = build_benchmark_dataset()
    engine = PromptEngineeringEngine(max_revisions=2)
    evaluator = PromptEvaluator()

    per_category: dict[str, dict[str, Any]] = {}
    legacy_scores: list[float] = []
    v4_scores: list[float] = []
    legacy_issues_total = 0
    v4_issues_total = 0
    v4_tokens_total = 0
    improved = 0
    regressed = 0
    samples: list[dict[str, Any]] = []

    counts: dict[str, int] = {}
    for item in dataset:
        cat = item["category"]
        if counts.get(cat, 0) >= limit_per_category:
            continue
        counts[cat] = counts.get(cat, 0) + 1
        model = item["model"]
        mode = item["mode"]
        ref_count = 1 if mode == "image_to_video" else 0

        old_ev = evaluator.evaluate(
            item["legacy_prompt"],
            model=model,
            mode=mode,
            duration=8,
            aspect="16:9",
            reference_count=ref_count,
            expected_subject=item["scene_brief"]["subject"],
        )
        new_res = engine.compose_and_optimize(
            item["scene_brief"],
            model=model,
            mode=mode,
            reference_count=ref_count,
        )
        new_ev = new_res["evaluation"]

        legacy_scores.append(old_ev["overall_score"])
        v4_scores.append(new_ev["overall_score"])
        old_issue_n = len(old_ev["detected_issues"]) + len(old_ev["model_compatibility_issues"]) + len(old_ev["contradictory_instructions"])
        new_issue_n = len(new_ev["detected_issues"]) + len(new_ev["model_compatibility_issues"]) + len(new_ev["contradictory_instructions"])
        legacy_issues_total += old_issue_n
        v4_issues_total += new_issue_n
        v4_tokens_total += int(len(new_res["final_prompt"].split()) * 1.35)
        if new_ev["overall_score"] > old_ev["overall_score"]:
            improved += 1
        elif new_ev["overall_score"] < old_ev["overall_score"]:
            regressed += 1

        bucket = per_category.setdefault(cat, {"count": 0, "legacy_sum": 0.0, "v4_sum": 0.0, "legacy_issues": 0, "v4_issues": 0})
        bucket["count"] += 1
        bucket["legacy_sum"] += old_ev["overall_score"]
        bucket["v4_sum"] += new_ev["overall_score"]
        bucket["legacy_issues"] += old_issue_n
        bucket["v4_issues"] += new_issue_n

        if counts[cat] == 1:
            samples.append({
                "id": item["id"],
                "category": cat,
                "model": model,
                "legacy_score": old_ev["overall_score"],
                "v4_score": new_ev["overall_score"],
                "legacy_prompt": item["legacy_prompt"],
                "v4_prompt": new_res["final_prompt"],
            })

    total = len(legacy_scores)
    elapsed_ms = round((time.perf_counter() - started) * 1000, 1)
    cat_summary = {
        cat: {
            "count": b["count"],
            "legacy_avg": round(b["legacy_sum"] / max(1, b["count"]), 2),
            "v4_avg": round(b["v4_sum"] / max(1, b["count"]), 2),
            "delta": round((b["v4_sum"] - b["legacy_sum"]) / max(1, b["count"]), 2),
            "legacy_issues": b["legacy_issues"],
            "v4_issues": b["v4_issues"],
        }
        for cat, b in per_category.items()
    }
    return {
        "total_prompts": total,
        "categories": len(cat_summary),
        "legacy_avg_score": round(sum(legacy_scores) / max(1, total), 2),
        "v4_avg_score": round(sum(v4_scores) / max(1, total), 2),
        "score_delta": round((sum(v4_scores) - sum(legacy_scores)) / max(1, total), 2),
        "improved_count": improved,
        "regressed_count": regressed,
        "legacy_total_issues": legacy_issues_total,
        "v4_total_issues": v4_issues_total,
        "avg_estimated_tokens": round(v4_tokens_total / max(1, total), 1),
        "elapsed_ms": elapsed_ms,
        "per_category": cat_summary,
        "samples": samples,
        "disclaimer": RUBRIC_DISCLAIMER + " So sánh đối chứng ChatGPT mẫu và render video thật trên model cloud vẫn cần đánh giá thủ công/blind review của người dùng.",
    }
