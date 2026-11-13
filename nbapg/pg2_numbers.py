"""Jersey numbers for NBA Playgrounds 2 players.

PG2 stores no jersey number in a player's data - the number exists only as
pixels in his own shirt texture - so an imported player would otherwise wear
the number of the PG1 team-mate whose kit he borrows. This list gives the
number each player wore for the team (and era) PG2 dresses him in, e.g. Kevin
Garnett in the 1996 Timberwolves kit: 21.

Compiled 2026-11-13 for the 128 PG2 players PG1 does not have. Most are
well-known numbers; the less certain ones were checked against NBA.com,
Wikipedia, Land of Basketball, Legends of Basketball, Stats Crew or StatMuse.
Tyronn Lue (ATL, 10) and Justin Patton (MIN, 24) were supplied by the user.
Only the influencer players (Jesser, CashNasty, Ronnie) are left out; they
keep the borrowed kit's number.
"""

from __future__ import annotations

NUMBERS: dict[str, str] = {
    "Moses Malone": "2",            # PHI 1982
    "Kobe Bryant": "24",            # LAL 2014
    "J.J. Barea": "5",              # DAL
    "Gorgui Dieng": "5",            # MIN
    "Jeff Hornacek": "14",          # UTA
    "Robert Horry": "25",           # HOU
    "Latrell Sprewell": "8",        # MIN
    "Jerry Stackhouse": "42",       # PHI
    "Antoine Walker": "8",          # BOS
    "Shareef Abdur-Rahim": "3",     # VAN/MEM
    "George Karl": "22",            # SAS (NBA.com)
    "Vernon Maxwell": "11",         # HOU
    "Kurt Rambis": "31",            # LAL
    "Steve Francis": "3",           # HOU
    "Dennis Smith": "1",            # DAL
    "Lauri Markkanen": "24",        # CHI
    "Bam Adebayo": "13",            # MIA
    "Frank Ntilikina": "11",        # NYK
    "Harry Giles": "20",            # SAC
    "Terrance Ferguson": "23",      # OKC
    "Ivan Rabb": "10",              # MEM
    "Justin Jackson": "25",         # SAC
    "O.G. Anunoby": "3",            # TOR
    "Ike Anignobu": "13",           # IND (StatMuse); PG2 misspells Anigbogu
    "Luke Kennard": "5",            # DET
    "Scottie Pipen": "33",          # CHI; PG2's misspelt duplicate of Pippen
    "Kenny Anderson": "7",          # BOS
    "Brent Barry": "17",            # SAS
    "Bill Bradley": "24",           # NYK
    "Shawn Bradley": "44",          # DAL
    "Darryl Dawkins": "53",         # PHI
    "Vlade Divac": "21",            # SAC
    "Richard Hamilton": "32",       # DET
    "Stephon Marbury": "3",         # NYK
    "Charles Oakley": "34",         # NYK
    "Jason Richardson": "23",       # GSW
    "Isaiah Rider": "34",           # POR
    "Doc Rivers": "25",             # ATL
    "Ralph Sampson": "50",          # HOU
    "Brian Scalabrine": "44",       # BOS
    "Amar’e Stoudemire": "32",  # PHO (PG2 uses a curly apostrophe)
    "Amar'e Stoudemire": "32",
    "Wally Szczerbiak": "10",       # MIN
    "Nick Van Exel": "9",           # LAL
    "Kenny Walker": "34",           # NYK
    "Jason Williams": "2",          # MEM
    "Dee Brown": "7",               # BOS
    "Mark Eaton": "53",             # UTA
    "Allan Houston": "20",          # NYK
    "Dan Majerle": "9",             # PHO
    "Calvin Murphy": "23",          # HOU
    "J.R. Reid": "34",              # CHA
    "Byron Scott": "4",             # LAL
    "Rik Smits": "45",              # IND
    "Kiki Vandeweghe": "55",        # DEN
    "Luke Walton": "4",             # LAL
    "Mahmoud Abdul-Rauf": "1",      # DEN
    "Nick Anderson": "25",          # SAC (Wikipedia)
    "Shane Battier": "31",          # HOU
    "Mike Bibby": "10",             # SAC
    "Bruce Bowen": "12",            # SAS
    "Marcus Camby": "23",           # DEN
    "Rex Chapman": "3",             # PHX
    "Brad Daugherty": "43",         # CLE
    "World B. Free": "21",          # CLE
    "Brian Grant": "55",            # MIA (NBA.com, Legends of Basketball)
    "Horace Grant": "54",           # CHI
    "Derek Harper": "12",           # DAL
    "Scott Hastings": "35",         # DET 1990-91 (Legends of Basketball)
    "Zydrunas Ilgauskas": "11",     # CLE
    "Eddie Jones": "6",             # MIA
    "Reggie Lewis": "35",           # BOS
    "Luc Longley": "13",            # CHI
    "Kenyon Martin": "4",           # DEN
    "Antonio McDyess": "24",        # DET
    "Drazen Petrovic": "3",         # NJN
    "Glen Rice": "41",              # MIA
    "Dennis Scott": "3",            # ORL
    "Brian Shaw": "20",             # LAL
    "Scott Skiles": "4",            # ORL
    "Steve Smith": "8",             # ATL
    "Peja Stojakovic": "16",        # SAC
    "Damon Stoudamire": "3",        # POR
    "Rod Strickland": "1",          # POR
    "Kevin Willis": "42",           # ATL
    "Yi Jianlian": "31",            # MIL
    "B.J. Armstrong": "10",         # CHI
    "Vin Baker": "44",              # SEA
    "Jon Barry": "20",              # HOU (Houston Chronicle, Land of Basketball)
    "Larry Brown": "11",            # Denver Rockets (Stats Crew)
    "Tom Chambers": "24",           # PHX
    "Vinny Del Negro": "15",        # SAS
    "Mike Dunleavy": "17",          # IND
    "Kendall Gill": "13",           # NJN
    "A.C. Green": "45",             # LAL
    "Jim Jackson": "22",            # DAL
    "Rick Mahorn": "44",            # DET
    "Jermaine O'Neal": "7",         # IND
    "Sam Perkins": "14",            # SEA
    "Ricky Pierce": "22",           # MIL
    "Tree Rollins": "30",           # ATL
    "John Salley": "22",            # DET
    "Charles Smith": "54",          # LAC
    "Reggie Theus": "24",           # CHI
    "Buck Williams": "52",          # NJN
    "Hot Rod Williams": "18",       # CLE
    "Taurean Prince": "12",         # ATL
    "Marco Belinelli": "18",        # PHI
    "Donovan Mitchell": "45",       # UTA
    "Kyle Kuzma": "0",              # LAL
    "Josh Hart": "3",               # LAL
    "Spencer Dinwiddie": "8",       # BKN
    "Domantas Sabonis": "11",       # IND
    "Kelly Olynyk": "9",            # MIA
    "James Johnson": "16",          # MIA
    "Robert Covington": "33",       # PHI
    "Paul Pierce": "34",            # BOS
    "Kareem Abdul-Jabbar": "33",    # LAL
    "Carlos Boozer": "5",           # CHI
    "Luca Doncic": "77",            # DAL; PG2 spells it Luca
    "Trae Young": "11",             # ATL
    "Zion Williamson": "1",         # NOP
    "Ja Morant": "12",              # MEM
    "DeAndre Ayton": "22",          # PHX
    "Kevin Garnett": "21",          # MIN 1996 (for re-imports of a PG1 player)
    "Tyronn Lue": "10",             # ATL 2007 (confirmed by the user)
    "Justin Patton": "24",          # MIN 2017 (confirmed by the user)
}


# PG2 players that name no team and whose kit carries no team code.
TEAMS: dict[str, str] = {
    "Dennis Smith": "DallasMavericks",
    "Luca Doncic": "DallasMavericks",
    "Scottie Pipen": "ChicagoBulls",
    "Taurean Prince": "AtlantaHawks",
    "Trae Young": "AtlantaHawks",
}


def team_for(name: str) -> str:
    return TEAMS.get(name, "")


def number_for(name: str) -> str:
    """The jersey number for a PG2 player, or "" when the list has none."""
    return NUMBERS.get(name, "")
