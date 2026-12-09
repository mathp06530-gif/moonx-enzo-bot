# Journal ENZO TREND

Le bot ajoute ici une ligne par crypto à chaque analyse 4h, et une ligne de sécurité seulement lorsqu'un stop est reposé.

Tant que `shapes_logged` est faux dans l'état, le premier passage écrit aussi la forme des réponses MoonX dans `logs/formes-premier-run.json` (clés et types, jamais le jeton, jamais les soldes).

## 2026-12-08 21:21 UTC — run stratégie (réel)
- TRADING RÉEL.
- Bougie 4h ouverte le 2026-12-08 16:00 UTC.
- Capital 17,95 USDT (unifiedBalance.total (17.9482) + PnL latent (0.0) + LOCKED_MARGIN ajouté (0.0). LOCKED_MARGIN non ajouté : marge bloquée nulle, ou déjà dans le total (availableFor.futures + LOCKED_MARGIN ≈ total). Hypothèse : total est le solde cash unifié, marge engagée comprise, sans le PnL latent (ajouté à part).). Mode BOOSTER, R = 3,00 %.
- [BTC] | Clôture 4h 47684,17 | EMA50 50565,71 | EMA200 60939,61 | Tendance B | ATR20 1705,08 | D 14,30 % | Position Aucune | Blocage N | Action Ouverture
- BTC, Notionnel cible 3,76, Minimum lu 5,00, Décision Arrondi au minimum
- BTC, Sens Short, Prix d'entrée 47495,40, SL 54288,72, Levier 4x, Marge 1,25 USDT, Notionnel 5,00 USDT, Risque 0,72 USDT
- [ETH] | Clôture 4h 1435,09 | EMA50 1509,89 | EMA200 1768,21 | Tendance B | ATR20 48,70 | D 13,58 % | Position Aucune | Blocage N | Action Ouverture
- ETH, Notionnel cible 3,97, Minimum lu 5,00, Décision Arrondi au minimum
- ETH, Sens Short, Prix d'entrée 1432,82, SL 1627,33, Levier 4x, Marge 1,25 USDT, Notionnel 5,00 USDT, Risque 0,68 USDT
- [BNB] | Clôture 4h 446,95 | EMA50 483,12 | EMA200 567,09 | Tendance B | ATR20 13,61 | D 12,18 % | Position Aucune | Blocage N | Action Ouverture
- BNB, Notionnel cible 4,42, Minimum lu 5,00, Décision Arrondi au minimum
- BNB, Sens Short, Prix d'entrée 447,47, SL 501,98, Levier 5x, Marge 1,00 USDT, Notionnel 5,00 USDT, Risque 0,61 USDT
- [SOL] | Clôture 4h 60,02 | EMA50 63,55 | EMA200 74,22 | Tendance B | ATR20 2,11 | D 14,04 % | Position Aucune | Blocage N | Action Ouverture
- SOL, Notionnel cible 3,83, Minimum lu 5,00, Décision Arrondi au minimum
- SOL, Sens Short, Prix d'entrée 59,98, SL 68,40, Levier 4x, Marge 1,25 USDT, Notionnel 5,00 USDT, Risque 0,70 USDT
- [XRP] | Clôture 4h 0,80 | EMA50 0,82 | EMA200 0,97 | Tendance B | ATR20 0,02 | D 12,42 % | Position Aucune | Blocage N | Action Ouverture
- XRP, Notionnel cible 4,33, Minimum lu 5,00, Décision Arrondi au minimum
- XRP, Sens Short, Prix d'entrée 0,79, SL 0,89, Levier 5x, Marge 1,00 USDT, Notionnel 5,00 USDT, Risque 0,62 USDT
- [ADA] | Clôture 4h 0,13 | EMA50 0,13 | EMA200 0,15 | Tendance B | ATR20 0,00 | D 12,52 % | Position Aucune | Blocage N | Action Ouverture
- ADA, Notionnel cible 4,30, Minimum lu 5,00, Décision Arrondi au minimum
- ADA, Sens Short, Prix d'entrée 0,13, SL 0,15, Levier 5x, Marge 1,00 USDT, Notionnel 5,00 USDT, Risque 0,63 USDT
- [DOGE] | Clôture 4h 0,05 | EMA50 0,05 | EMA200 0,06 | Tendance B | ATR20 0,00 | D 13,54 % | Position Aucune | Blocage N | Action Ouverture
- DOGE, Notionnel cible 3,98, Minimum lu 5,00, Décision Arrondi au minimum
- DOGE, Sens Short, Prix d'entrée 0,05, SL 0,06, Levier 4x, Marge 1,25 USDT, Notionnel 5,00 USDT, Risque 0,68 USDT
- [AVAX] | Clôture 4h 5,72 | EMA50 5,91 | EMA200 6,93 | Tendance B | ATR20 0,18 | D 12,67 % | Position Aucune | Blocage N | Action Ouverture
- AVAX, Notionnel cible 4,25, Minimum lu 5,00, Décision Arrondi au minimum
- AVAX, Sens Short, Prix d'entrée 5,71, SL 6,43, Levier 5x, Marge 1,00 USDT, Notionnel 5,00 USDT, Risque 0,63 USDT
- [LINK] | Clôture 4h 7,37 | EMA50 8,00 | EMA200 9,21 | Tendance B | ATR20 0,24 | D 13,15 % | Position Aucune | Blocage N | Action Ouverture
- LINK, Notionnel cible 4,09, Minimum lu 5,00, Décision Arrondi au minimum
- LINK, Sens Short, Prix d'entrée 7,34, SL 8,30, Levier 4x, Marge 1,25 USDT, Notionnel 5,00 USDT, Risque 0,66 USDT
- [INJ] | Clôture 4h 5,11 | EMA50 5,53 | EMA200 6,39 | Tendance B | ATR20 0,24 | D 18,46 % | Position Aucune | Blocage N | Action Ouverture
- INJ, Notionnel cible 2,92, Minimum lu 5,00, Décision Sauté : minimum
- INJ : min × D dépasse 1,5 × R × capital

## 2026-12-09 00:40 UTC — run stratégie (réel)
- TRADING RÉEL.
- Bougie 4h ouverte le 2026-12-08 20:00 UTC.
- Capital 18,03 USDT (unifiedBalance.total (17.9167) + PnL latent (0.11322015000035414) + LOCKED_MARGIN ajouté (0.0). LOCKED_MARGIN non ajouté : marge bloquée nulle, ou déjà dans le total (availableFor.futures + LOCKED_MARGIN ≈ total). Hypothèse : total est le solde cash unifié, marge engagée comprise, sans le PnL latent (ajouté à part).). Mode BOOSTER, R = 3,00 %.
- [BTC] | Clôture 4h 47328,08 | EMA50 50438,74 | EMA200 60806,20 | Tendance B | ATR20 1652,39 | D 13,97 % | Position Short | Blocage N | Action Rien
- [ETH] | Clôture 4h 1429,18 | EMA50 1506,73 | EMA200 1764,92 | Tendance B | ATR20 47,00 | D 13,16 % | Position Short | Blocage N | Action Rien
- [BNB] | Clôture 4h 446,55 | EMA50 481,68 | EMA200 565,90 | Tendance B | ATR20 13,13 | D 11,76 % | Position Short | Blocage N | Action Rien
- [SOL] | Clôture 4h 59,70 | EMA50 63,40 | EMA200 74,08 | Tendance B | ATR20 2,03 | D 13,63 % | Position Short | Blocage N | Action Rien
- [XRP] | Clôture 4h 0,79 | EMA50 0,82 | EMA200 0,97 | Tendance B | ATR20 0,02 | D 12,14 % | Position Short | Blocage N | Action Rien
- [ADA] | Clôture 4h 0,13 | EMA50 0,13 | EMA200 0,15 | Tendance B | ATR20 0,00 | D 12,41 % | Position Short | Blocage N | Action Rien
- [DOGE] | Clôture 4h 0,05 | EMA50 0,05 | EMA200 0,06 | Tendance B | ATR20 0,00 | D 13,27 % | Position Short | Blocage N | Action Rien
- [AVAX] | Clôture 4h 5,68 | EMA50 5,90 | EMA200 6,91 | Tendance B | ATR20 0,18 | D 12,34 % | Position Short | Blocage N | Action Rien
- [LINK] | Clôture 4h 7,27 | EMA50 7,97 | EMA200 9,19 | Tendance B | ATR20 0,24 | D 13,05 % | Position Short | Blocage N | Action Rien
- [INJ] | Clôture 4h 5,07 | EMA50 5,51 | EMA200 6,38 | Tendance B | ATR20 0,23 | D 18,09 % | Position Aucune | Blocage N | Action Ouverture
- INJ, Notionnel cible 2,99, Minimum lu 5,00, Décision Sauté : minimum
- INJ : min × D dépasse 1,5 × R × capital

## 2026-12-09 05:03 UTC — run stratégie (réel)
- TRADING RÉEL.
- Bougie 4h ouverte le 2026-12-09 00:00 UTC.
- Capital 18,30 USDT (unifiedBalance.total (17.9167) + PnL latent (0.38185270406681693) + LOCKED_MARGIN ajouté (0.0). LOCKED_MARGIN non ajouté : marge bloquée nulle, ou déjà dans le total (availableFor.futures + LOCKED_MARGIN ≈ total). Hypothèse : total est le solde cash unifié, marge engagée comprise, sans le PnL latent (ajouté à part).). Mode BOOSTER, R = 3,00 %.
- [BTC] | Clôture 4h 47441,34 | EMA50 50321,19 | EMA200 60675,36 | Tendance B | ATR20 1620,19 | D 13,66 % | Position Short | Blocage N | Action Rien
- [ETH] | Clôture 4h 1422,28 | EMA50 1503,41 | EMA200 1761,61 | Tendance B | ATR20 46,51 | D 13,08 % | Position Short | Blocage N | Action Rien
- [BNB] | Clôture 4h 444,60 | EMA50 480,23 | EMA200 564,71 | Tendance B | ATR20 12,92 | D 11,63 % | Position Short | Blocage N | Action Rien
- [SOL] | Clôture 4h 59,58 | EMA50 63,25 | EMA200 73,94 | Tendance B | ATR20 2,00 | D 13,42 % | Position Short | Blocage N | Action Rien
- [XRP] | Clôture 4h 0,79 | EMA50 0,82 | EMA200 0,96 | Tendance B | ATR20 0,02 | D 11,92 % | Position Short | Blocage N | Action Rien
- [ADA] | Clôture 4h 0,13 | EMA50 0,13 | EMA200 0,15 | Tendance B | ATR20 0,00 | D 12,25 % | Position Short | Blocage N | Action Rien
- [DOGE] | Clôture 4h 0,05 | EMA50 0,05 | EMA200 0,06 | Tendance B | ATR20 0,00 | D 13,13 % | Position Short | Blocage N | Action Rien
- [AVAX] | Clôture 4h 5,64 | EMA50 5,89 | EMA200 6,90 | Tendance B | ATR20 0,17 | D 12,26 % | Position Short | Blocage N | Action Rien
- [LINK] | Clôture 4h 7,18 | EMA50 7,94 | EMA200 9,17 | Tendance B | ATR20 0,23 | D 13,09 % | Position Short | Blocage N | Action Rien
- [INJ] | Clôture 4h 5,05 | EMA50 5,49 | EMA200 6,37 | Tendance B | ATR20 0,22 | D 17,63 % | Position Aucune | Blocage N | Action Ouverture
- INJ, Notionnel cible 3,11, Minimum lu 5,00, Décision Sauté : minimum
- INJ : min × D dépasse 1,5 × R × capital

## 2026-12-09 08:55 UTC — run stratégie (réel)
- TRADING RÉEL.
- Bougie 4h ouverte le 2026-12-09 04:00 UTC.
- Capital 17,69 USDT (unifiedBalance.total (17.9167) + PnL latent (-0.2234244074892953) + LOCKED_MARGIN ajouté (0.0). LOCKED_MARGIN non ajouté : marge bloquée nulle, ou déjà dans le total (availableFor.futures + LOCKED_MARGIN ≈ total). Hypothèse : total est le solde cash unifié, marge engagée comprise, sans le PnL latent (ajouté à part).). Mode BOOSTER, R = 3,00 %.
- [BTC] | Clôture 4h 48267,71 | EMA50 50240,67 | EMA200 60554,01 | Tendance B | ATR20 1601,09 | D 13,27 % | Position Short | Blocage N | Action Rien
- BTC, ancien SL 54292,83, nouveau SL 53732,42, meilleure clôture 47328,08, ATR 1601,09
- [ETH] | Clôture 4h 1438,15 | EMA50 1500,85 | EMA200 1758,48 | Tendance B | ATR20 45,81 | D 12,74 % | Position Short | Blocage N | Action Rien
- ETH, ancien SL 1627,66, nouveau SL 1605,51, meilleure clôture 1422,28, ATR 45,8083
- [BNB] | Clôture 4h 449,84 | EMA50 479,04 | EMA200 563,58 | Tendance B | ATR20 12,76 | D 11,34 % | Position Short | Blocage N | Action Rien
- BNB, ancien SL 502,0772, nouveau SL 495,6233, meilleure clôture 444,6000, ATR 12,7558
- [SOL] | Clôture 4h 60,32 | EMA50 63,14 | EMA200 73,81 | Tendance B | ATR20 1,97 | D 13,08 % | Position Short | Blocage N | Action Rien
- SOL, ancien SL 68,4244, nouveau SL 67,4673, meilleure clôture 59,5800, ATR 1,9718
- [XRP] | Clôture 4h 0,80 | EMA50 0,82 | EMA200 0,96 | Tendance B | ATR20 0,02 | D 11,64 % | Position Short | Blocage N | Action Rien
- XRP, ancien SL 0,888380, nouveau SL 0,880206, meilleure clôture 0,787400, ATR 0,023202
- [ADA] | Clôture 4h 0,13 | EMA50 0,13 | EMA200 0,15 | Tendance B | ATR20 0,00 | D 11,98 % | Position Short | Blocage N | Action Rien
- ADA, ancien SL 0,145261, nouveau SL 0,142395, meilleure clôture 0,127000, ATR 0,00384873
- [DOGE] | Clôture 4h 0,05 | EMA50 0,05 | EMA200 0,06 | Tendance B | ATR20 0,00 | D 12,81 % | Position Short | Blocage N | Action Rien
- DOGE, ancien SL 0,055568, nouveau SL 0,054448, meilleure clôture 0,048210, ATR 0,00155954
- [AVAX] | Clôture 4h 5,68 | EMA50 5,88 | EMA200 6,89 | Tendance B | ATR20 0,17 | D 11,93 % | Position Short | Blocage N | Action Rien
- AVAX, ancien SL 6,4337, nouveau SL 6,3151, meilleure clôture 5,6370, ATR 0,169523
- [LINK] | Clôture 4h 7,25 | EMA50 7,91 | EMA200 9,15 | Tendance B | ATR20 0,23 | D 12,74 % | Position Short | Blocage N | Action Rien
- LINK, ancien SL 8,3032, nouveau SL 8,1011, meilleure clôture 7,1770, ATR 0,231017
- [INJ] | Clôture 4h 5,14 | EMA50 5,48 | EMA200 6,36 | Tendance B | ATR20 0,22 | D 17,17 % | Position Aucune | Blocage N | Action Ouverture
- INJ, Notionnel cible 3,09, Minimum lu 5,00, Décision Sauté : minimum
- INJ : min × D dépasse 1,5 × R × capital
