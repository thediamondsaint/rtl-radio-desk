"""Radio band catalogue, categories, and built-in channel plans for Radio Desk."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Band:
    label: str
    start: int
    stop: int
    mode: str
    bin_size: int
    threshold: int
    channels: range | None = None
    peak: bool = False
    category: str = ""
    description: str = ""


FM_CHANNELS = range(88_100_000, 108_000_000, 200_000)
AM_CHANNELS = range(530_000, 1_711_000, 10_000)
AIR_CHANNELS = range(118_000_000, 137_000_000, 25_000)
WEATHER_CHANNELS = range(162_400_000, 162_550_001, 25_000)

CATEGORIES = ("All bands", "Broadcast", "Shortwave & HF", "Amateur radio", "Aviation",
              "Marine", "Weather & space", "Public safety & business", "Consumer radios",
              "Data & remote control", "Custom")


CB_CHANNELS = (
    (1, 26_965_000), (2, 26_975_000), (3, 26_985_000), (4, 27_005_000),
    (5, 27_015_000), (6, 27_025_000), (7, 27_035_000), (8, 27_055_000),
    (9, 27_065_000), (10, 27_075_000), (11, 27_085_000), (12, 27_105_000),
    (13, 27_115_000), (14, 27_125_000), (15, 27_135_000), (16, 27_155_000),
    (17, 27_165_000), (18, 27_175_000), (19, 27_185_000), (20, 27_205_000),
    (21, 27_215_000), (22, 27_225_000), (23, 27_255_000), (24, 27_235_000),
    (25, 27_245_000), (26, 27_265_000), (27, 27_275_000), (28, 27_285_000),
    (29, 27_295_000), (30, 27_305_000), (31, 27_315_000), (32, 27_325_000),
    (33, 27_335_000), (34, 27_345_000), (35, 27_355_000), (36, 27_365_000),
    (37, 27_375_000), (38, 27_385_000), (39, 27_395_000), (40, 27_405_000),
)


def _cb_channels():
    names = {9: "CB 9 · emergency", 19: "CB 19 · highway", 36: "CB 36 · LSB calling",
             37: "CB 37 · AM calling", 38: "CB 38 · LSB calling"}
    return {hz: names.get(channel, f"CB {channel}") for channel, hz in CB_CHANNELS}


def _frs_channels():
    shared = (462_562_500, 462_587_500, 462_612_500, 462_637_500, 462_662_500,
              462_687_500, 462_712_500)
    frs_only = (467_562_500, 467_587_500, 467_612_500, 467_637_500, 467_662_500,
                467_687_500, 467_712_500)
    gmrs_only = (462_550_000, 462_575_000, 462_600_000, 462_625_000, 462_650_000,
                 462_675_000, 462_700_000, 462_725_000)
    plan = {}
    for number, hz in enumerate(shared, 1):
        plan[hz] = f"FRS/GMRS {number}"
    for number, hz in enumerate(frs_only, 8):
        plan[hz] = f"FRS {number}"
    for number, hz in enumerate(gmrs_only, 15):
        plan[hz] = f"GMRS {number}"
    return plan


def _pmr_channels():
    return {446_006_250 + 12_500 * index: f"PMR446 {index + 1}" for index in range(8)}


CHANNEL_PLANS = {
    "Shortwave": {
        3_330_000: "CHU 3.330 MHz time signal",
        5_000_000: "WWV/WWVH 5 MHz time signal",
        7_850_000: "CHU 7.850 MHz time signal",
        10_000_000: "WWV/WWVH 10 MHz time signal",
        14_670_000: "CHU 14.670 MHz time signal",
        15_000_000: "WWV/WWVH 15 MHz time signal",
        20_000_000: "WWV 20 MHz time signal",
    },
    "CB": _cb_channels(),
    "10m": {
        28_200_000: "10 m beacons (28.200 MHz)",
        28_400_000: "10 m SSB calling (28.400 USB)",
        29_600_000: "10 m FM calling (29.600)",
        29_680_000: "10 m FM simplex (29.680)",
    },
    "6m": {
        50_125_000: "6 m SSB calling (50.125 USB)",
        50_400_000: "6 m AM calling (50.400)",
        52_525_000: "6 m FM calling (52.525)",
    },
    "2m": {
        144_200_000: "2 m SSB calling (144.200 USB)",
        144_390_000: "APRS (144.390 FM)",
        145_800_000: "ISS & satellites (145.800 FM)",
        146_520_000: "2 m FM national calling",
    },
    "1.25m": {
        222_100_000: "1.25 m SSB calling (222.100 USB)",
        223_500_000: "1.25 m FM calling (223.500)",
    },
    "70cm": {
        432_100_000: "70 cm SSB/CW calling (432.100 USB)",
        433_920_000: "433.92 ISM / weak-signal",
        435_000_000: "Satellite downlinks (435 MHz)",
        446_000_000: "70 cm FM national calling",
    },
    "33cm": {927_500_000: "33 cm FM calling (927.500)"},
    "23cm": {1_296_100_000: "23 cm SSB/CW calling (1296.100)"},
    "Airband": {
        121_500_000: "121.5 · emergency / guard",
        121_600_000: "121.6 · ground control",
        122_800_000: "122.8 · UNICOM",
        123_450_000: "123.45 · air-to-air",
    },
    "MilAir": {243_000_000: "243.0 · military emergency / guard (UHF)"},
    "ADS-B": {1_090_000_000: "1090 MHz ADS-B / Mode S (1090ES)"},
    "Marine": {
        156_300_000: "Marine Ch 6 · intership safety",
        156_425_000: "Marine Ch 68 · recreational",
        156_450_000: "Marine Ch 9 · commercial calling",
        156_475_000: "Marine Ch 69 · recreational",
        156_525_000: "Marine Ch 70 · DSC (digital)",
        156_575_000: "Marine Ch 71 · recreational",
        156_625_000: "Marine Ch 72 · recreational",
        156_650_000: "Marine Ch 13 · bridge-to-bridge",
        156_675_000: "Marine Ch 73 · commercial",
        156_725_000: "Marine Ch 74 · commercial",
        156_800_000: "Marine Ch 16 · distress & calling",
        156_875_000: "Marine Ch 77 · port operations",
        157_150_000: "Marine Ch 22A · coast guard / commercial",
    },
    "AIS": {
        161_975_000: "AIS Channel A (161.975 MHz)",
        162_025_000: "AIS Channel B (162.025 MHz)",
    },
    "Weather": {
        162_400_000: "WX-1 162.400 MHz", 162_425_000: "WX-2 162.425 MHz",
        162_450_000: "WX-3 162.450 MHz", 162_475_000: "WX-4 162.475 MHz",
        162_500_000: "WX-5 162.500 MHz", 162_525_000: "WX-6 162.525 MHz",
        162_550_000: "WX-7 162.550 MHz",
    },
    "APT": {
        137_100_000: "NOAA-19 APT (137.100 MHz)",
        137_620_000: "NOAA-15 APT (137.620 MHz)",
        137_912_500: "NOAA-18 / Meteor APT (137.9125 MHz)",
    },
    "21cm": {1_420_405_800: "Neutral hydrogen line (1420.4058 MHz)"},
    "FRS": _frs_channels(),
    "MURS": {
        151_820_000: "MURS 1 (151.820)", 151_880_000: "MURS 2 (151.880)",
        151_940_000: "MURS 3 (151.940)", 154_570_000: "MURS 4 (154.570)",
        154_600_000: "MURS 5 (154.600)",
    },
    "PMR": _pmr_channels(),
    "RC315": {315_000_000: "315 MHz remote controls / keyfobs"},
    "ISM433": {433_920_000: "433.92 MHz ISM / sensors / remotes"},
    "ISM868": {868_300_000: "868.3 MHz ISM / sensors"},
    "ISM915": {915_000_000: "915 MHz ISM / LoRa / meters"},
}

BANDS = {
    # Broadcast
    "FM broadcast (88–108 MHz)": Band(
        "FM", 88_000_000, 108_000_000, "WFM", 25_000, 7, FM_CHANNELS,
        category="Broadcast",
        description="Stereo music and news · 200 kHz stations · local call signs come from FCC data"),
    "AM broadcast (520–1730 kHz)": Band(
        "AM", 520_000, 1_730_000, "AM", 1000, 11, AM_CHANNELS, category="Broadcast",
        description="Medium-wave talk, news and sports · 10 kHz channels · distant stations come in at night"),
    "VHF TV broadcast (174–216 MHz)": Band(
        "VHF-TV", 174_000_000, 216_000_000, "NFM", 100_000, 6, category="Broadcast",
        description="Digital TV channels 7–13 · 6 MHz ATSC carriers · wideband peaks show active stations"),
    # Shortwave & HF
    "Shortwave · full sweep (3–30 MHz)": Band(
        "Shortwave", 3_000_000, 30_000_000, "AM", 2500, 10, category="Shortwave & HF",
        description="Whole HF spectrum: international broadcast, time signals, utility and ham SSB · below 24 MHz needs direct sampling"),
    "Shortwave · 49 m (5.9–6.2 MHz)": Band(
        "SW-49", 5_900_000, 6_200_000, "AM", 1000, 10, category="Shortwave & HF",
        description="49 m international broadcast band · AM · best after sunset"),
    "Shortwave · 41 m (7.1–7.6 MHz)": Band(
        "SW-41", 7_100_000, 7_600_000, "AM", 1000, 10, category="Shortwave & HF",
        description="41 m international broadcast band · AM · strong evening signals"),
    "Shortwave · 31 m (9.4–9.9 MHz)": Band(
        "SW-31", 9_400_000, 9_900_000, "AM", 1000, 10, category="Shortwave & HF",
        description="31 m international broadcast band · AM · good day and night coverage"),
    "Shortwave · 25 m (11.6–12.2 MHz)": Band(
        "SW-25", 11_600_000, 12_200_000, "AM", 1000, 10, category="Shortwave & HF",
        description="25 m international broadcast band · AM · best in daylight hours"),
    "Shortwave · 19 m (15.1–15.8 MHz)": Band(
        "SW-19", 15_100_000, 15_800_000, "AM", 1000, 10, category="Shortwave & HF",
        description="19 m international broadcast band · AM · daytime shortwave"),
    "Shortwave · 16 m (17.45–17.95 MHz)": Band(
        "SW-16", 17_450_000, 17_950_000, "AM", 1000, 10, category="Shortwave & HF",
        description="16 m international broadcast band · AM · daytime shortwave"),
    "Shortwave · 13 m (21.45–21.85 MHz)": Band(
        "SW-13", 21_450_000, 21_850_000, "AM", 1000, 10, category="Shortwave & HF",
        description="13 m international broadcast band · AM · strong daytime signals"),
    "CB radio · 11 m (26.955–27.415 MHz)": Band(
        "CB", 26_955_000, 27_415_000, "AM", 1000, 9, category="Shortwave & HF",
        description="40-channel citizens band · AM/SSB voice · Ch 9 emergency, Ch 19 highway"),
    # Amateur radio
    "10 m amateur (28.0–29.7 MHz)": Band(
        "10m", 28_000_000, 29_700_000, "USB", 2500, 10, category="Amateur radio",
        description="HF ham band · SSB/CW and FM · 28.400 SSB calling, 29.600 FM · opens during solar peaks"),
    "6 m amateur (50–54 MHz)": Band(
        "6m", 50_000_000, 54_000_000, "NFM", 5000, 10, peak=True, category="Amateur radio",
        description="Magic band · SSB 50.125, AM 50.400, FM 52.525 · summer sporadic-E openings"),
    "2 m amateur (144–148 MHz)": Band(
        "2m", 144_000_000, 148_000_000, "NFM", 5000, 10, peak=True, category="Amateur radio",
        description="VHF ham band · FM repeaters and simplex · 146.520 national calling, 144.200 SSB, 145.800 satellite"),
    "1.25 m amateur (222–225 MHz)": Band(
        "1.25m", 222_000_000, 225_000_000, "NFM", 5000, 10, peak=True, category="Amateur radio",
        description="UHF ham band · FM 223.500 calling, SSB 222.100 · fewer repeaters than 2 m"),
    "70 cm amateur (420–450 MHz)": Band(
        "70cm", 420_000_000, 450_000_000, "NFM", 5000, 10, peak=True, category="Amateur radio",
        description="UHF ham band · FM repeaters/simplex · 446.000 calling, 432.100 SSB/CW, 435 satellite"),
    "33 cm amateur (902–928 MHz)": Band(
        "33cm", 902_000_000, 928_000_000, "NFM", 5000, 10, peak=True, category="Amateur radio",
        description="Microwave ham band shared with 915 MHz ISM · 927.5 FM calling"),
    "23 cm amateur (1240–1300 MHz)": Band(
        "23cm", 1_240_000_000, 1_300_000_000, "NFM", 5000, 10, peak=True, category="Amateur radio",
        description="Microwave ham band · 1296.100 SSB/CW calling · satellite downlinks"),
    # Aviation
    "Airband voice (118–137 MHz)": Band(
        "Airband", 117_987_500, 137_000_000, "AM", 3200, 11, AIR_CHANNELS, True, category="Aviation",
        description="Civil aircraft AM voice · 25 kHz channels · 121.5 emergency/guard · double-click a channel to listen"),
    "Nav beacons & ILS (108–117.975 MHz)": Band(
        "Nav", 108_000_000, 117_975_000, "AM", 12_500, 8, peak=True, category="Aviation",
        description="VOR navigation and instrument landing systems · AM carriers · use a low threshold"),
    "UHF military aviation (225–400 MHz)": Band(
        "MilAir", 225_000_000, 400_000_000, "AM", 25_000, 11, peak=True, category="Aviation",
        description="Military UHF airband AM voice · 243.000 emergency guard · wide band, large peak-hold scan"),
    "ADS-B transponders (1089–1091 MHz)": Band(
        "ADS-B", 1_089_000_000, 1_091_000_000, "NFM", 25_000, 8, peak=True, category="Aviation",
        description="1090 MHz aircraft transponders · decode on the Aircraft radar tab · scan shows transponder activity"),
    # Marine
    "Marine VHF (156–162.05 MHz)": Band(
        "Marine", 156_000_000, 162_050_000, "NFM", 5000, 10, peak=True, category="Marine",
        description="VHF marine voice · Ch 16 distress/calling, Ch 13 bridge, Ch 6 safety · 25 kHz channels"),
    "Marine AIS (161.9–162.1 MHz)": Band(
        "AIS", 161_900_000, 162_100_000, "NFM", 12_500, 9, peak=True, category="Marine",
        description="Automatic Identification System vessel tracking · 161.975 and 162.025 MHz · short digital bursts"),
    # Weather & space
    "NOAA weather radio (162.375–162.575 MHz)": Band(
        "Weather", 162_375_000, 162_575_000, "NFM", 3200, 8, WEATHER_CHANNELS, category="Weather & space",
        description="Continuous weather broadcasts · WX-1 to WX-7 · 162.400–162.550 MHz"),
    "Weather satellites · APT (137.1–138.0 MHz)": Band(
        "APT", 137_100_000, 138_000_000, "NFM", 5000, 8, peak=True, category="Weather & space",
        description="NOAA-15/18/19 and Meteor low-Earth-orbit weather images · listen for the 2.4 kHz APT tone"),
    "Hydrogen line · 21 cm (1419–1421 MHz)": Band(
        "21cm", 1_419_000_000, 1_421_000_000, "NFM", 12_500, 8, category="Weather & space",
        description="Neutral hydrogen emission near 1420.405 MHz · radio astronomy science band"),
    # Public safety & business
    "Public safety · VHF high (150–174 MHz)": Band(
        "VHF-PS", 150_000_000, 174_000_000, "NFM", 5000, 10, peak=True,
        category="Public safety & business",
        description="VHF public safety and business voice · NFM · 7.5/12.5/15 kHz channels · local agencies vary by county"),
    "Public safety · UHF (450–470 MHz)": Band(
        "UHF-PS", 450_000_000, 470_000_000, "NFM", 5000, 10, peak=True,
        category="Public safety & business",
        description="UHF public safety, fire and business voice · NFM · paired repeater channels"),
    "Public safety · 800 MHz (851–870 MHz)": Band(
        "PS800", 851_000_000, 870_000_000, "NFM", 12_500, 10, peak=True,
        category="Public safety & business",
        description="800 MHz trunked systems and public safety voice · control channels appear as steady peaks"),
    # Consumer radios
    "FRS & GMRS (462–468 MHz)": Band(
        "FRS", 462_000_000, 468_000_000, "NFM", 7500, 8, peak=True, category="Consumer radios",
        description="Family Radio Service and GMRS handhelds · 22 channels · 462/467 MHz FM"),
    "MURS (151.82–154.60 MHz)": Band(
        "MURS", 151_760_000, 154_660_000, "NFM", 7500, 8, peak=True, category="Consumer radios",
        description="Multi-Use Radio Service · 5 VHF channels · 151.820–154.600 MHz · NFM"),
    "PMR446 (446.0–446.2 MHz)": Band(
        "PMR", 446_000_000, 446_200_000, "NFM", 6250, 8, peak=True, category="Consumer radios",
        description="European licence-free handhelds · 8 channels · 446.00625–446.09375 MHz · NFM"),
    # Data & remote control
    "315 MHz remote controls (314.5–316.5 MHz)": Band(
        "RC315", 314_500_000, 316_500_000, "NFM", 12_500, 10, peak=True, category="Data & remote control",
        description="OOK remote keyfobs, garage doors and wireless switches · short bursts · use peak-hold"),
    "433 MHz ISM & sensors (433.05–434.79 MHz)": Band(
        "ISM433", 433_050_000, 434_790_000, "NFM", 6250, 8, peak=True, category="Data & remote control",
        description="433.92 MHz remotes, weather sensors and IoT · the Sensors tab decodes many devices"),
    "868 MHz ISM (868.0–868.6 MHz)": Band(
        "ISM868", 868_000_000, 868_600_000, "NFM", 6250, 8, peak=True, category="Data & remote control",
        description="European 868 MHz ISM sensors and telemetry · 868.3 MHz centre"),
    "915 MHz ISM (902–928 MHz)": Band(
        "ISM915", 902_000_000, 928_000_000, "NFM", 5000, 9, peak=True, category="Data & remote control",
        description="North American 915 MHz ISM, LoRa, meters and sensors · overlaps the 33 cm ham band"),
    "Paging (929–932 MHz)": Band(
        "Paging", 929_000_000, 932_000_000, "NFM", 12_500, 9, peak=True, category="Data & remote control",
        description="Narrowband FSK paging and utility links · watch for steady carriers"),
    # Custom
    "Custom range": Band(
        "Custom", 144_000_000, 148_000_000, "NFM", 5000, 8, category="Custom",
        description="Your own start/stop range, mode and threshold · 0.5–1766 MHz, minimum span 0.010 MHz"),
}


def bands_for_category(category):
    """Return band picker entries for a category name ('All bands' lists everything)."""
    if category == "All bands":
        return tuple(BANDS)
    return tuple(name for name, band in BANDS.items() if band.category == category)


def band_for_label(label):
    """Return the picker key whose saved spectrum label matches, or None."""
    return next((name for name, band in BANDS.items() if band.label == label), None)


def resolve_channel(hz, tolerance_hz=5_000):
    """Find the nearest named shortcut channel within tolerance: (label, name) or None."""
    best = None
    best_difference = None
    for label, plan in CHANNEL_PLANS.items():
        for frequency, name in plan.items():
            difference = abs(frequency - hz)
            if difference <= tolerance_hz and (best_difference is None or difference < best_difference):
                best = (label, name)
                best_difference = difference
    return best
