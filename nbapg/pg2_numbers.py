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


# What is printed on each PG2 player's own jersey, by the number his blueprint's
# name begins with. Read off every lettering picture by eye, 2027-01-01. Where it
# differs from NUMBERS the game prints another number than he wore.
PRINTED: dict[str, str] = dict(row.split(":") for row in """
001:3 002:33 003:1 004:3 005:30 006:40 007:6 008:32 009:1 010:17 011:22 012:44
013:50 014:30 015:10 016:55 017:21 018:15 019:22 020:11 021:20 022:44 023:33 024:34
025:11 026:42 027:2 028:44 029:4 030:17 031:3 032:12 033:6 034:32 035:21 036:32
037:33 038:2 039:10 040:2 041:2 042:1 043:1 044:33 045:7 046:34 048:24 049:33
050:34 051:4 052:4 053:13 054:10 055:1 056:19 057:13 058:11 059:00 060:42 061:25
062:0 063:22 064:23 065:23 066:3 067:11 068:7 069:25 071:3 072:0 073:8 074:6
075:0 076:25 077:41 078:23 079:12 080:3 081:1 082:6 083:3 084:20 085:55 086:21
087:7 088:13 089:0 090:23 091:13 092:7 093:2 094:8 095:2 096:35 097:0 098:11
099:24 100:6 101:7 102:11 103:12 104:23 105:33 106:36 107:11 108:3 109:5 110:9
111:16 112:13 113:4 114:1 115:3 117:22 118:27 119:0 120:30 121:21 122:15 123:8
124:25 125:14 126:7 127:35 128:32 129:24 130:27 131:0 132:42 133:7 136:10 137:2
138:00 139:1 140:7 141:40 142:12 143:21 146:9 147:13 148:24 150:8 151:14 153:22
154:21 155:9 156:4 158:9 159:23 160:11 162:11 163:11 165:3 166:1 167:9 168:17
170:15 171:1 172:44 173:14 174:34 175:28 176:9 177:4 178:11 179:32 180:7 181:17
182:0 183:11 184:30 185:20 186:32 187:15 188:35 189:1 190:22 191:26 192:20 193:10
196:42 197:6 198:15 200:9 201:30 202:12 203:20 204:9 205:1 206:23 207:13 209:8
210:12 211:4 212:50 213:7 214:2 215:53 216:11 217:32 218:14 219:16 220:9 221:24
222:4 223:16 224:36 225:22 226:33 227:3 228:99 229:15 230:32 231:7 232:22 233:19
234:25 235:10 236:44 237:00 238:24 239:12 240:0 241:15 242:7 243:15 245:10 246:41
247:32 248:5 249:10 250:40 251:23 252:24 253:33 254:5 255:1 256:15 257:34 258:11
259:14 260:21 261:2 262:17 263:5 264:21 265:5 266:21 267:8 268:8 269:23 270:13
271:99 272:0 273:9 274:13 275:43 276:15 277:5 278:41 279:30 280:17 281:5 282:23
283:24 284:20 285:44 286:10 287:14 288:25 289:18 290:5 291:8 292:42 293:8 294:3
295:22 296:24 297:11 298:31 299:3 300:32 301:32 302:32 303:33 304:36 305:2 306:11
307:22 308:33 309:5 310:5 311:00 312:33 313:1 315:23 316:4 317:3 319:2 320:8
321:24 322:20 323:0 324:2 325:20 326:5 327:1 328:1 329:1 330:24 331:13 332:24
333:11 334:20 335:23 336:10 337:25 339:3 340:13 341:5 342:6 344:13 345:35 346:3
347:1 348:15 349:20 350:40 351:9 352:15 353:20 354:9 355:91 356:10 357:33 358:12
359:1 360:31 362:33 363:12 364:15 365:13 366:15 369:12 370:10 371:12 372:32 373:16
374:4 375:11 376:1 377:55 378:44 379:2 380:1 381:2 382:22 383:14 384:44 385:00
386:13 387:7 389:7 390:17 391:24 392:44 393:53 394:21 395:32 397:10 398:3 399:34
400:23 401:34 402:25 403:50 404:44 405:1 406:10 407:9 408:7 409:2 410:7 411:53
412:20 413:9 414:23 415:34 416:4 417:45 418:55 419:4 420:1 421:25 422:31 423:10
424:12 425:23 426:3 427:43 428:21 429:44 430:54 431:12 432:35 433:11 434:6 435:35
436:13 437:6 438:24 439:3 440:41 441:3 442:20 443:4 444:8 445:16 446:3 447:1
448:42 449:9 450:10 451:42 452:20 453:11 454:24 455:15 456:17 457:13 458:45 459:24
460:44 461:7 462:14 463:22 464:30 465:22 466:54 467:24 468:52 469:18 470:11 471:7
472:8 475:20 476:4 477:44 478:21 479:2 480:13 481:9 484:8 485:3 486:11 487:13
489:2 491:5 493:5 494:11 495:34 496:5 499:32 500:50 501:90 503:4 504:2 505:12
506:99 507:1 508:12 509:18 510:45 511:0 512:5 513:8 514:11 515:9 516:16 517:33
518:17 519:20 520:34 521:23 522:33 523:5 566:23 567:10 568:2 569:9 570:0 571:23
573:17 574:0 575:33 576:36 577:5 578:14 580:21 581:26 582:11 583:30 584:9 585:4
586:7 587:2K 588:77 589:11 590:1 591:12 592:22 593:3 594:2 595:7 596:6 597:33
598:40 599:33 601:11 602:22 603:8 604:0 605:15 608:13 609:0 610:3
""".split())
