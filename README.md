# ENZO TREND — bot MoonX

Bot de suivi de tendance sur les futures USDT de MoonX. Il est mécanique : aucun avis, aucun modèle de langage. Il applique la stratégie **ENZO TREND** en **mode BOT BOOSTER** (risque **R = 3 %** du capital futures par trade).

**Par défaut, le bot trade en réel.** Si la variable `DRY_RUN` n'existe pas, ou si elle vaut `false`, les ordres partent sur votre compte MoonX. Le cron GitHub peut se déclencher dans les minutes qui suivent l'arrivée de ce code sur `main`. Lisez la section [Avant le premier passage](#avant-le-premier-passage) avant d'ajouter le secret.

## Risque

Le mode BOOSTER peut faire perdre **plus de 80 % du capital** avant un rétablissement. Sur le backtest 2021–2026, le pire creux est d'environ **−84 %** (environ −70 % en mode AGRESSIF). Il n'y a pas de take-profit : une position sort par son stop, ou quand la tendance 4h s'inverse. Le stop est suiveur : il se resserre, il ne recule jamais, et il n'y a pas de renforcement.

Le capital visé au départ est petit (environ 20 €, soit **21,7 USDT** au taux BCE du 08/12/2026 : 1 € = 1,0846 $). Le bot recalcule le capital à chaque passage à partir du compte, il ne fige pas 21,7.

Univers, et rien d'autre : **BTC, ETH, BNB, SOL, XRP, ADA, DOGE, AVAX, LINK, INJ**. Une position maximum par crypto. Marge **isolée** (`marginMode: isolated`), mode **futures** (jamais « degen »).

## Ce que fait un passage

GitHub ne sait pas lancer une action toutes les minutes. Le workflow tourne **toutes les 5 minutes** (`cron: */5 * * * *`, heure UTC). Deux choses :

1. **Contrôle de sécurité, à chaque passage.** Pour chaque position **ouverte par le bot**, on vérifie que le stop **suivi** (le SL actuel, pas le stop du premier jour) est bien chez MoonX. S'il manque ou s'il est plus éloigné, on le repose. S'il est déjà plus serré, on le garde et on ne l'éloigne pas. Rien d'autre n'est modifié.
2. **Stratégie, seulement si une bougie 4h s'est close** depuis le dernier passage (00:00, 04:00, 08:00, 12:00, 16:00, 20:00 UTC). On compare l'horodatage mémorisé dans `state/state.json` à la dernière bougie close. Un cron en retard ne rate pas la bougie, et ne la traite qu'une fois.

Indicateurs, sur les bougies **déjà closes** uniquement : EMA 50 et EMA 200 des clôtures (alpha = 2/(n+1), première valeur = moyenne simple), ATR 20 de Wilder. Distance de stop **D = 4 × ATR(20) / clôture**.

- Tendance haussière si EMA50 > EMA200, baissière si EMA50 < EMA200.
- Pas de position : on ouvre dans le sens de la tendance, sauf blocage après stop.
- Long alors que la tendance devient baissière (ou l'inverse) : on ferme, puis on ouvre dans l'autre sens.
- Déjà dans le bon sens : pas de nouvelle position. Le stop suiveur peut se resserrer (voir plus bas).
- Si la dernière sortie du bot est au prix du stop (ou une liquidation), ce sens reste bloqué jusqu'au croisement inverse des EMA.

Levier : **L = plancher de 1 / (1,5 × D + 0,005)**, entre **1x et 20x**. Exemple : D = 7,5 % → 8x. Notionnel = capital × R / D. Marge = notionnel / L. La somme des marges ne dépasse pas **80 %** du capital. Sinon la taille est réduite, ou le trade est sauté s'il passerait sous le minimum.

## Stop suiveur

À chaque run 4h, pour chaque position du bot (jamais une position manuelle) :

- meilleure clôture 4h depuis l'ouverture, en partant du prix d'entrée (short : la plus basse, long : la plus haute) ;
- stop candidat = cette clôture + 4 × ATR(20) pour un short, ou − 4 × ATR(20) pour un long ;
- le stop ne recule pas : short = le plus bas des deux, long = le plus haut ;
- on n'envoie l'ordre que si le nouveau stop est plus serré d'au moins 0,1 % ;
- `set_futures_tp_sl` remplace le stop de cette position. On vérifie qu'il reste exactement un stop actif au nouveau prix. Si l'appel échoue, l'ancien stop est conservé.

L'état mémorise le SL actuel, la meilleure clôture et la date de mise à jour. Pour les positions déjà ouvertes, la première fois : meilleure clôture = prix d'entrée, SL actuel = stop actif lu sur MoonX.

## Take-profit partiel

À l'ouverture, et au run 4h suivant pour une position qui n'en a pas encore : TP = entrée − 1 × ATR(20) (short) ou entrée + 1 × ATR(20) (long), clôture de **50 %** seulement. L'ordre renvoie aussi le stop actuel, au même prix, pour ne pas l'effacer. On ne le pose pas si la moitié du notionnel est sous le minimum d'ordre (`TP partiel sauté : moitié sous le minimum`), ni si le cours a déjà dépassé ce niveau. Quand cette moitié est sortie, le stop du reste passe au prix d'entrée s'il est plus serré, puis le suiveur et l'inversion de tendance continuent. Pas de second take-profit.

## Historique (bilan)

Chaque passage met à jour trois fichiers, sans jamais y écrire l'URL ni le jeton. Le workflow les commit avec l'état. Les nombres utilisent le point décimal.

| Fichier | Contenu |
| --- | --- |
| `logs/equity.csv` | Une ligne par run 4h, et au plus une par heure pour les contrôles entre deux bougies. Colonnes : `horodatage_utc`, `capital_total`, `solde_dispo_futures`, `marge_engagee`, `pnl_latent`, `nb_positions`. |
| `logs/trades.csv` | Une ligne par trade du bot, complétée à la fermeture. Colonnes : `position_id`, `crypto`, `sens`, `ouverture_utc`, `prix_entree`, `levier`, `marge`, `notionnel`, `sl_initial`, `risque_usdt`, `d_pct`, `fermeture_utc`, `prix_sortie`, `raison` (`Stop`, `Inversion` ou `autre`), `pnl_realise`, `frais`, `duree_heures`. |
| `logs/orders.csv` | Chaque ordre envoyé. Colonnes : `horodatage_utc`, `crypto`, `type` (`ouverture`, `cloture`, `pose_sl`, `deplacement_sl`, `sl_repos`, `tp_partiel`, `tp_partiel_rempli`), `prix`, `resultat` (`OK` ou `erreur`). Une moitié sortie est aussi une ligne `raison = TP partiel` dans `trades.csv`, identifiant `positionId#partiel`, sans fermer la ligne du reste. |

La première ligne d'equity et les 9 shorts ouverts le 08/12/2026 vers 21:20 UTC sont repris de l'état et du journal de ce run. Le solde dispo de cette ligne est la lecture du compte au début du run (17,9482 USDT) ; la marge engagée est la somme des marges alors ouvertes. Les frais ne sont remplis que si MoonX les donne.

## Sécurité (compte réel dès le premier passage)

- Le bot ne gère **que les positions notées dans `state/state.json`**. Toute autre position est **manuelle** : la crypto est ignorée. On ne la ferme pas, on ne modifie pas son stop, et on n'ouvre pas une position du bot sur cette crypto tant qu'elle est là. Aujourd'hui, un long BTC manuel (par exemple `positionId` `6b1851f9fafe177c9c226c27`) est donc laissé tel quel, sans que cet identifiant soit codé en dur : la règle vaut pour n'importe quelle position absente de l'état.
- Aucun ordre d'ouverture sans un `stopLossPrice` valide (long : sous l'entrée, short : au-dessus), posé **dans** `open_futures_position`. Juste après, le bot relit la position. Si le stop n'est pas confirmé au prix prévu, **il ferme cette position**.
- Si le capital, les bougies, les positions ou le minimum d'ordre ne se lisent pas **sans ambiguïté**, l'action est sautée et l'erreur est écrite en gros dans le journal. Le bot ne choisit pas un champ au hasard.
- Une crypto en erreur n'arrête pas les autres. Le workflow se termine en erreur (GitHub peut vous envoyer un e-mail) seulement pour une erreur nouvelle sur la bougie en cours.
- Le jeton n'est jamais écrit dans les logs. L'URL `MOONX_MCP_URL` non plus.

Le premier passage enregistre la **forme** des réponses MoonX (clés et types, pas les montants, pas le jeton) dans `logs/formes-premier-run.json` et dans le journal Actions. Si une forme ne correspond pas à ce que le bot sait lire, **aucun ordre** n'est envoyé pour cette action. Lisez ce fichier.

## Avant le premier passage

1. Créez un jeton MCP sur la page sécurité du compte [moon-x.io](https://moon-x.io).
2. Sur GitHub : **Settings → Secrets and variables → Actions → Secrets → New repository secret**.
   - Name : `MOONX_MCP_URL`
   - Value : `https://api.moon-x.io/mcp?token=mcp_…` (l'URL complète, avec le jeton).
3. **Settings → Actions → General → Workflow permissions** : autorisez la lecture **et l'écriture** (Read and write), pour que le bot puisse enregistrer `state/state.json`. La branche `main` ne doit pas exiger une revue obligatoire, sinon ce commit d'état sera refusé.
4. Onglet **Actions** : si GitHub le demande, cliquez sur **Enable Actions** pour autoriser le workflow « Bot ENZO TREND ».
5. Si vous voulez **d'abord observer sans ordres**, créez la variable **avant** d'ajouter le secret (ou tout de suite après, avant le premier cron) : **Settings → Secrets and variables → Actions → Variables → New variable**, nom `DRY_RUN`, valeur `true`.

Sans l'étape 5, le premier cron qui trouve le secret **achète et vend pour de vrai**.

## Variables

| Nom | Où | Défaut si absente | Rôle |
| --- | --- | --- | --- |
| `MOONX_MCP_URL` | Secret | — | URL MCP avec le jeton. Sans elle, le bot s'arrête et n'envoie rien. |
| `DRY_RUN` | Variable | **`false` (réel)** | `true` = simulation : calculs et lectures seulement, aucun ordre. `false` ou variable supprimée = ordres réels. |
| `MODE` | Variable | `BOOSTER` (3 %) | `AGRESSIF` = 2 %, `EQUILIBRE` = 1 %. Plafond dur : 3 %. |
| `MIN_NOTIONAL_USDT` | Variable | aucune | Minimum de notionnel **que vous confirmez**. Voir plus bas. |

Pour passer de la simulation au réel : mettez la variable `DRY_RUN` à `false`, ou supprimez-la. Le prochain passage (au plus tard quelques minutes après, parfois plus si GitHub retarde le cron) enverra des ordres.

Pour un essai manuel : **Actions → Bot ENZO TREND → Run workflow**. Le champ `dry_run` vide reprend la variable du dépôt (donc le réel, si vous ne l'avez pas mise à `true`). Écrire `true` force une simulation pour ce passage seulement. `force_strategy` relance l'analyse même si la bougie 4h n'est pas nouvelle.

## Minimum d'ordre (petit capital)

MoonX ne publie pas clairement la taille minimale. Le cahier des charges proposait de supposer 5 USDT. **Ce bot ne le fait pas** : deviner un minimum sur un compte réel peut arrondir plusieurs positions en même temps et les faire sortir ensemble.

Une ouverture n'a lieu que si le minimum est connu, dans cet ordre :

1. une valeur déjà lue dans un message d'erreur MoonX explicite (`Minimum notional is 10 USDT`), mémorisée dans l'état ;
2. la variable `MIN_NOTIONAL_USDT` ;
3. une phrase explicite du même type dans la description de l'outil.

Sinon la décision est **« Sauté : minimum illisible »** et rien n'est envoyé. La phrase « min 5 USDT margin » du mode degen **n'est pas** un notionnel : elle est ignorée.

Quand le minimum est connu, les règles du cahier des charges s'appliquent :

- si le notionnel calculé est sous le minimum **et** que le minimum vaut **10 USDT ou plus**, le trade est sauté (l'arrondi a fait tomber un petit compte de 21,7 à 7,7 USDT en backtest) ;
- si le minimum est sous 10 et que `minimum × D ≤ 1,5 × R × capital`, on arrondit au minimum ;
- sinon on saute ;
- si la marge (80 % du capital, et le disponible unifié s'il est lisible) ne suffit pas, on réduit, puis on saute plutôt que de passer sous le minimum.

Exemple BOOSTER, capital 21,7 USDT, D = 8 % : notionnel cible = 21,7 × 0,03 / 0,08 = **8,14 USDT**. Avec un minimum de 5, on ouvre 8,14. Avec un minimum de 10, on saute, même si 10 × 0,08 reste sous 1,5 × R × capital.

Le journal d'un ordre contient : notionnel cible, minimum lu, décision (`Normal`, `Arrondi au minimum`, `Réduit : marge`, `Sauté : minimum`, `Sauté : marge`, `Sauté : minimum illisible`).

## Arrêter le bot

**Actions → Bot ENZO TREND → ⋯ → Disable workflow.**

Les positions déjà ouvertes **restent sur MoonX**, avec le stop qui y est posé. Le bot ne les surveille plus tant que le workflow est désactivé. Les réactiver reprend le fichier d'état.

Vous pouvez aussi remettre `DRY_RUN` à `true` : le bot continue de lire le compte et d'écrire le journal, sans envoyer d'ordre.

## GitHub peut retarder ou éteindre le cron

- Le planning `*/5 * * * *` est un **minimum**. GitHub retarde souvent les crons de plusieurs minutes. Ce n'est pas grave pour la stratégie : le bot compare les horodatages de bougies, il ne se fie pas à l'heure exacte du lancement.
- GitHub **désactive les workflows planifiés après 60 jours sans activité** sur le dépôt. Chaque mise à jour de `state/state.json` ou du journal est un commit (`[skip ci]`, pour ne pas relancer les tests) et compte comme une activité.

## Lancer en local

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
# éditez .env : collez MOONX_MCP_URL, laissez DRY_RUN=true
python -m bot.main --dry-run --once
```

`--dry-run` force la simulation, même si `DRY_RUN=false`. Il n'existe pas de drapeau pour forcer le réel : le réel, c'est l'absence de `--dry-run` **et** `DRY_RUN` vide ou `false`. Le fichier `.env` n'est pas commité.

```bash
python3 -m pytest
```

## Fichiers

| Fichier | Rôle |
| --- | --- |
| `bot/main.py` | Programme lancé par GitHub Actions |
| `bot/mcp_client.py` | MCP MoonX (JSON-RPC, réponse JSON ou SSE), retries, aucun ordre sans stop |
| `bot/indicators.py` | EMA et ATR |
| `bot/strategy.py` | Règles et détection de la bougie 4h close |
| `bot/sizing.py` | Levier, notionnel, petit capital |
| `bot/safety_check.py` | Le stop enregistré est-il toujours là ? |
| `bot/cycle.py` | Un passage complet |
| `state/state.json` | Positions du bot, blocages, dernière bougie 4h |
| `logs/journal.md` | Journal en français |
| `.github/workflows/bot.yml` | Cron 5 min et lancement manuel |

## Formes MoonX acceptées (à vérifier au premier passage)

Le bot ne devine pas. S'il voit autre chose, il saute et écrit les clés reçues.

**Capital** (`get_account_overview`).

- Compte au solde unifié (`unifiedBalance.enabled` vrai, cas du compte propriétaire) : capital = `unifiedBalance.total` + somme des PnL latents des positions futures. `spotBalances` n'est pas ajouté (c'est le même pot). Hypothèse : `total` est le cash, **sans** le PnL latent.
- `futuresBalances.LOCKED_MARGIN` est la marge déjà dans les positions. On l'ajoute seulement s'il est clair que `total` ne la contient pas (`availableFor.futures` ≈ `total` alors que la marge bloquée est positive). Si `LOCKED_MARGIN` vaut 0, ou si `availableFor.futures + LOCKED_MARGIN` ≈ `total`, on ne l'ajoute pas. Si les deux lectures se contredisent, le capital est refusé.
- Le plafond de marge libre est `unifiedBalance.availableFor.futures`.
- Sans solde unifié : objet `futures`, `futuresWallet` ou `wallets.futures`. Total = `balance` + `unrealizedPnl` (aussi `unrealized_pnl`, `unrealizedPnlUsdt`). Si `equity` est aussi présent, il doit confirmer cette somme (écart max 1 % ou 0,05 USDT), sinon refus. Si `balance` et le PnL latent sont absents tous les deux, `equity` seul est accepté et le journal le dit.

**Bougies** (`get_candles`, symbole du type `BTC`, 500 bougies 4h) : liste, ou clé `candles` (sinon `data`, `klines` ou `items`).

- Heure d'ouverture : `openTime`, `open_time`, `startTime`, `start_time`, ou `time` (réponse réelle de `get_candles` : ouverture en millisecondes, alignée sur une frontière 4h). La bougie dont l'ouverture + 4 h est encore dans le futur est écartée.
- `closeTime` seul est accepté seulement s'il tombe exactement 4h après une frontière (ou 1 ms avant, format type Binance).
- Un tableau n'est accepté que si l'index 6 confirme que l'index 0 est l'ouverture (écart de 4h ou 4h−1 ms).
- **`timestamp` ou `t` seuls sont refusés** (ouverture ou clôture : on ne choisit pas). `time` est accepté : c'est l'ouverture.
- Cours : `open/high/low/close` ou `o/h/l/c`. Espacement exact de 4h. Au moins 200 bougies closes. La bougie dont l'ouverture + 4h est encore dans le futur est écartée.

**Positions** (`list_futures_positions`, `mode: futures`) : une liste, la clé `positions`, ou une seule liste dans l'objet. **`[]` veut dire aucune position**, pas une forme illisible. Chaque ligne doit avoir `positionId`, un symbole rattaché à une des 10 cryptos (`BTC`, `BTCUSDT`, `BTC-USDT`…), et `side` égal à `long` ou `short`. Une seule ligne illisible **bloque tous les ordres du passage**. La marge vient de `margin`, `marginUsdt`, `isolatedMargin`, `initialMargin`, ou à défaut de `notional / leverage` si les deux sont là. Sans marge lisible sur une position, aucune nouvelle ouverture (le plafond de 80 % serait inventé). Le PnL latent (`unrealizedPnl` et équivalents) est lu pour le capital unifié ; s'il manque sur une position ouverte, le capital est refusé plutôt que de supposer zéro.

**Prix** : `price`, `last`, `lastPrice` ou `markPrice`. S'ils se contredisent de plus de 1 %, pas d'ordre. Le prix de la bougie n'est pas utilisé à la place.

**Stops** : une liste, ou la clé `orders`, `tpSlOrders` ou `items`. Prix : `stopLossPrice`, ou `triggerPrice` quand `type` ou `orderType` désigne un stop (pas un take-profit). Les statuts `cancelled` et `filled` (ainsi que `triggered`) sont ignorés. Une liste vide veut dire « aucun stop ». Une liste illisible veut dire « on ne sait pas » : on ne repose rien, et une ouverture toute neuve dont le stop ne peut pas être confirmé est fermée.

**Historique** : `trades`, `history` ou `items`, avec `positionId`, `exitPrice` (ou `closePrice`) et `status`. Une liquidation compte comme un stop.

**Symbole** : on demande d'abord `BTC`. On n'essaie `BTCUSDT` que si le message d'erreur dit clairement que le symbole est inconnu, puis on mémorise celui qui a renvoyé des bougies valides.

**Arrondi des prix envoyés** (le pas de cotation n'est pas publié) : 2 décimales au-dessus de 1000, 4 au-dessus de 1, 6 au-dessus de 0,01, sinon 8. Un stop relu est accepté s'il est à moins de **0,1 %** du prix enregistré. Une sortie est « au stop » si elle est au-delà du stop ou à moins de **0,5 %** (glissement).

Si le premier passage réel montre d'autres clés dans `logs/formes-premier-run.json`, le bot aura sauté les ordres. Il faudra alors adapter les lecteurs dans `bot/parsing.py` à ces clés exactes, pas en choisir une au jugé.
