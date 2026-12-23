"""Every print-relevant number of the engine in one place.

Usage: ``from relief_anything.engine import settings``. Lengths are in
millimetres unless the name says otherwise; the values come from the
printed and verified reference generator (Bavarian and other arms).
"""

# --- input limits (checked before the image is decoded) ------------------
MAX_INPUT_BYTES = 40 * 1024 * 1024  # larger raster files are refused
MAX_SVG_BYTES = 5 * 1024 * 1024  # vector files are small by nature
MAX_INPUT_PIXELS = 40_000_000  # decompression bomb guard
MIN_INPUT_PX = 16  # shorter sides hold no printable motif
SVG_RASTER_PX = 3000  # long side of a rasterised SVG

# --- cache of repeated work (per process) --------------------------------
CACHE_MAX_BYTES = 192 * 1024 * 1024  # arrays of all entries together
CACHE_MAX_ENTRIES = 32  # uploads, studies and reduced plate maps

# --- working resolution ---------------------------------------------------
WORK_PITCH_MM = 0.1  # coarsest pixel pitch of the classification
MAX_WORK_PX = 3000  # long side limit of the working image
ANALYSIS_PX = 1000  # long side used to find the palette
PREVIEW_MAX_PX = 1200  # long side limit of the preview PNG
SURFACE_CLASSIFY_PX = 700  # classification of the live 3D view
LOW_RESOLUTION_PITCH_MM = 0.25  # coarser source pixels raise a warning
LOW_RESOLUTION_PX = 500  # analysis warns below this long side
UPSCALE_SMOOTHING_FROM = 1.5  # smooth class borders above this factor

# --- background -----------------------------------------------------------
ALPHA_OPAQUE = 128  # alpha from which a pixel is material
MIN_TRANSPARENT_SHARE = 0.002  # less transparency is a rounding artefact
BACKGROUND_DELTA_E = 12.0  # Lab distance that still is the border colour
BACKGROUND_REACH_DELTA_E = 40.0  # fringe limit towards the background
BORDER_SHARE_AUTO = 0.85  # uniform border needed to remove it by itself
BORDER_SHARE_FORCED = 0.30  # enough when the user asks for removal

# --- palette --------------------------------------------------------------
HISTOGRAM_STEP = 4.0  # Lab bin edge of the colour histogram
SAME_COLOUR_DELTA_E = 14.0  # closer colour peaks are one colour
ACCENT_DELTA_E = 24.0  # small colours must differ this much to survive
ACCENT_SHARE = 0.02  # colours below this area share are accents
MIN_COLOUR_SHARE = 0.0005  # smaller colours are noise
MIN_PATCH_PX = 24  # smallest connected patch of a real colour
FLAT_GRADIENT_DELTA_E = 5.0  # neighbours this close are a flat area
BLEND_DELTA_E = 9.0  # distance to a mix of two colours: a fringe
SHADING_HUE_DEGREES = 32.0  # shading keeps the hue within this angle
SHADING_SOFT_SHARE = 0.30  # soft border share that marks a gradient
SHADING_STEP_DELTA_E = 9.0  # step across a border that counts as soft
NEUTRAL_CHROMA = 14.0  # below this a colour has no usable hue

# --- flat art versus photo ------------------------------------------------
PHOTO_SOFT_SHARE = 0.5  # gentle steps dominate the changes of a photo
PHOTO_UNIFORM_SHARE = 0.6  # photos have fewer uniform pixels than this

# --- classification and thin features -------------------------------------
CORE_DELTA_E = 26.0  # certain pixels lie this close to their colour
DARK_LIGHTNESS = 20.0  # Lab L below which a colour counts as black
WHITE_LIGHTNESS = 82.0  # Lab L above which a neutral colour is white
FRINGE_BRIGHT_L = 40.0  # lighter fringe pixels never become black
PROTECT_CORE_PX = 12  # parts with this many certain pixels survive
MIN_AREA_MM2 = 0.30  # smaller specks are merged away
PHOTO_MIN_AREA_MM2 = 2.0  # photos keep only larger areas
PHOTO_MIN_FEATURE_MM = 0.8  # photos get wider minimum lines
LIGHT_MIN_FEATURE_MM = 0.8  # raised light lines on a dark base
SPUR_LENGTH_MM = 0.5  # shorter centre line stubs at corners are ignored

# --- glints on shaded gold ---------------------------------------------------
HIGHLIGHT_MAX_SHARE = 0.0004  # glint size, share of the motif area
HIGHLIGHT_RING_MM = 0.4  # ring that is examined around a speck
HIGHLIGHT_GOLD_SHARE = 0.5  # that much gold around it: a glint

# --- engraving of fine dark strokes inside the top colour -----------------
ENGRAVE_CONTRAST_L = 30.0  # top colour must be this much lighter
ENGRAVE_MIN_STROKES = 12  # fewer strokes are deliberate details
ENGRAVE_MAX_LENGTH_SHARE = 0.04  # longest stroke, share of the long side
ENGRAVE_MAX_THICKNESS_SHARE = 0.0043  # thicker spots (pupils) stay dark
HATCH_MIN_LENGTH_SHARE = 0.0024  # shorter outline stubs stay dark
ENGRAVE_GOLD_SHARE = 0.90  # ring share that must be the top colour
ENGRAVE_FOREIGN_SHARE = 0.10  # other colours in the source keep it dark
ENGRAVE_DEPTH_MM = 0.36  # recess below the flat top

# --- heights ---------------------------------------------------------------
LIGHT_LIGHTNESS = 80.0  # Lab L of colours that need extra thickness
LIGHT_CONTRAST_L = 20.0  # "over a darker colour" starts here
LIGHT_BAND_MM = 1.2  # thickness of a light colour over a darker one
COLOUR_BAND_MM = 0.6  # thickness of every other colour band
MIN_BASE_MM = 0.6  # a thinner plate breaks
MAX_BASE_MM = 20.0  # sanity limit of the request
MIN_RELIEF_SCALE = 1.0  # thinner bands let the colour below shine through
MAX_RELIEF_SCALE = 3.0  # higher walls show more of the bands below
MAX_TEXTURE_MM = 1.5  # higher shading relief breaks off

# --- outline ---------------------------------------------------------------
MAX_LONG_SIDE_MM = 600.0  # sanity limit of the request
MIN_LONG_SIDE_MM = 20.0  # smaller objects cannot show colours
NECK_MM = 1.6  # thinnest connection between two halves of the plate
BRIDGE_MM = 3.0  # width of an added connecting bridge
MIN_HOLE_MM2 = 6.0  # smaller holes in the plate are filled
MIN_ISLAND_MM2 = 1.0  # smaller separate motif specks are dropped
CORNER_RADIUS_SHARE = 0.08  # rounded plate: radius / short side

# --- vector geometry and mesh ----------------------------------------------
SMOOTH_SIGMA_PX = 1.5  # blur before marching squares
SIMPLIFY_MM = 0.03  # polygon simplification tolerance
SLIVER_RADIUS_MM = 0.012  # thinner region parts are slivers
MIN_REGION_AREA_MM2 = 0.06  # smaller region parts are specks

# --- surface texture ---------------------------------------------------------
TEXTURE_MIN_MM = 0.01  # the texture never has exactly zero thickness
TEXTURE_GRID_MM = 0.15  # vertex pitch of the height field
TEXTURE_MAX_CELLS = 1800  # coarser grid for very large plates
TEXTURE_BLUR_MM = 0.3  # smoothing of the shading
TEXTURE_OVERLAP_MM = 0.24  # the skin dips into the flat slab
TEXTURE_EVEN_L_RANGE = 12.0  # smaller shading range: no texture
