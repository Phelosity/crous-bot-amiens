# 🏠 Bot Telegram — Surveillance des logements CROUS

Bot Python qui surveille automatiquement le site
[trouverunlogement.lescrous.fr](https://trouverunlogement.lescrous.fr/tools/47/search)
et envoie une notification Telegram dès qu'un **nouveau** logement apparaît
pour une ville donnée (Amiens / 80000 par défaut).

## ⚠️ Avant de commencer

- Ce bot scrute un service public officiel. Utilisez un intervalle de scan
  raisonnable (30 s par défaut) pour ne pas surcharger le site, et respectez
  les conditions d'utilisation du CROUS. Vous êtes seul(e) responsable de
  l'usage que vous en faites.
- La **recherche de logements est publique** : la connexion à un compte
  CROUS (`USE_LOGIN=true`) n'est **pas nécessaire** pour recevoir les
  notifications. Elle est fournie en option car demandée dans le cahier des
  charges, mais son formulaire de connexion (portail fédéré) peut évoluer
  côté CROUS — voir la section [Connexion CROUS](#connexion-crous-optionnelle).

## 📁 Structure du projet

```
project/
├── bot.py                 # Point d'entrée, boucle de surveillance
├── config.py               # Chargement de la configuration (.env)
├── database.py              # Base SQLite des logements déjà vus
├── scraper.py               # Scraping Playwright (extraction + filtrage)
├── telegram_notifier.py     # Notifications Telegram (voir note ci-dessous)
├── requirements.txt
├── .env.example
├── .gitignore
├── Dockerfile
├── docker-compose.yml
├── deploy/crous-bot.service      # Service systemd (VPS Ubuntu)
├── .github/workflows/deploy.yml  # CI/CD : déploiement + redémarrage
└── README.md
```

> **Note sur `telegram_notifier.py`** : le fichier a été renommé depuis
> `telegram.py` (nom prévu initialement) car un fichier local `telegram.py`
> entrerait en conflit avec le package `python-telegram-bot`, qui s'importe
> lui-même via `import telegram`. C'est la seule déviation par rapport à
> l'arborescence demandée.

## 🚀 Installation locale

### 1. Prérequis
- Python 3.12
- pip

### 2. Cloner et installer

```bash
cd project
python3 -m venv .venv
source .venv/bin/activate        # Windows : .venv\Scripts\activate
pip install -r requirements.txt
playwright install --with-deps chromium
```

### 3. Configurer

```bash
cp .env.example .env
```

Éditez `.env` :

| Variable | Description |
|---|---|
| `TELEGRAM_BOT_TOKEN` | Token du bot obtenu via [@BotFather](https://t.me/BotFather) |
| `TELEGRAM_CHAT_ID` | Votre chat ID (via [@userinfobot](https://t.me/userinfobot)) |
| `CITY_FILTER` / `POSTAL_CODE_FILTER` | Ville et code postal ciblés (`AMIENS` / `80000` par défaut) |
| `USE_LOGIN` | `true` pour se connecter avec un compte CROUS (optionnel) |
| `CROUS_EMAIL` / `CROUS_PASSWORD` | Identifiants CROUS, requis seulement si `USE_LOGIN=true` |
| `SCAN_INTERVAL_SECONDS` | Fréquence de scan (30 s par défaut) |
| `HEADLESS` | `false` pour voir le navigateur pendant les tests |

### 4. Créer le bot Telegram

1. Ouvrez une conversation avec [@BotFather](https://t.me/BotFather), tapez `/newbot`, suivez les instructions → récupérez le **token**.
2. Envoyez un message à votre bot une première fois.
3. Ouvrez [@userinfobot](https://t.me/userinfobot) (ou utilisez `https://api.telegram.org/bot<TOKEN>/getUpdates` après avoir écrit à votre bot) pour récupérer votre **chat_id**.

### 5. Lancer le bot

```bash
python bot.py
```

Le bot :
- envoie un message de démarrage sur Telegram,
- enregistre silencieusement les logements déjà en ligne (pas de spam initial, sauf `NOTIFY_ON_FIRST_RUN=true`),
- puis scrute le site toutes les `SCAN_INTERVAL_SECONDS` secondes et notifie chaque nouveauté.

## 📩 Format des notifications

```
🏠 Nouveau logement CROUS disponible !

📍 Résidence : ...
💰 Prix : ...
📐 Surface : ...
🛏 Type : ...
🔗 Lien direct : ...
```

Le bot notifie également :
- 🤖 au démarrage,
- 🔴 si le site devient inaccessible (après épuisement des tentatives),
- 🟢 quand le site redevient accessible.

## 🛡️ Gestion des erreurs

- **Retry automatique** avec backoff exponentiel (`RETRY_BACKOFF_BASE`, jusqu'à `MAX_RETRIES` tentatives, plafonné à 10 min entre essais).
- **Reconnexion automatique** si la session CROUS semble expirée (quand `USE_LOGIN=true`).
- **Capture d'écran automatique** dans `screenshots/` à chaque erreur Playwright (login ou scan), utile pour diagnostiquer un changement de structure du site.
- **Logs complets** dans `logs/bot.log` (rotation automatique, 5 fichiers de 5 Mo) + console.
- **Jamais de doublon** : chaque annonce est identifiée par son ID unique (`/accommodations/<id>`) et stockée en clé primaire SQLite — impossible d'être notifié deux fois pour la même annonce.

## 🥷 Discrétion anti-détection

- User-agents réalistes tirés aléatoirement au démarrage.
- Locale `fr-FR`, fuseau `Europe/Paris`, viewport standard.
- Masquage de `navigator.webdriver`.
- Délais aléatoires entre les actions (frappe clavier, navigation, clics) pour imiter un comportement humain.

## 🔑 Connexion CROUS (optionnelle)

Mettez `USE_LOGIN=true` et renseignez `CROUS_EMAIL` / `CROUS_PASSWORD` pour
activer la connexion. Le CROUS utilise un système d'authentification fédéré
qui peut changer d'apparence : si la connexion échoue, le bot le journalise,
prend une capture d'écran (`screenshots/login_*.png`) et **continue de
fonctionner normalement pour la surveillance**, celle-ci ne nécessitant pas
de compte. Si besoin, ajustez les sélecteurs dans `scraper.py::login()`
selon le HTML réel du formulaire au moment de l'utilisation.

## 🐳 Docker

```bash
cp .env.example .env   # puis complétez .env
docker compose up -d --build
docker compose logs -f
```

Les dossiers `data/`, `logs/` et `screenshots/` sont montés en volumes pour
persister entre les redémarrages du conteneur.

## 🖥️ Déploiement sur un VPS Ubuntu (systemd)

```bash
sudo useradd -m -s /bin/bash crousbot
sudo mkdir -p /opt/crous-bot
sudo chown crousbot:crousbot /opt/crous-bot

# En tant qu'utilisateur crousbot :
git clone <votre-repo> /opt/crous-bot
cd /opt/crous-bot
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
playwright install --with-deps chromium
cp .env.example .env   # puis complétez .env

# Installation du service :
sudo cp deploy/crous-bot.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now crous-bot.service
sudo systemctl status crous-bot.service
journalctl -u crous-bot.service -f
```

`Restart=always` dans le service systemd garantit un redémarrage automatique
en cas de crash.

## ⚙️ GitHub Actions (déploiement + redémarrage automatique)

Le workflow `.github/workflows/deploy.yml` se connecte en SSH à votre VPS à
chaque push sur `main`, met à jour le code et redémarre le service. Il tourne
aussi toutes les 30 minutes comme filet de sécurité supplémentaire (en plus
de `Restart=always` côté systemd).

Configurez ces secrets dans **Settings → Secrets and variables → Actions** :

| Secret | Valeur |
|---|---|
| `VPS_HOST` | Adresse IP ou nom d'hôte du VPS |
| `VPS_USER` | Utilisateur SSH (ex : `crousbot`) |
| `VPS_SSH_KEY` | Clé privée SSH autorisée sur le VPS |

L'utilisateur doit pouvoir exécuter `sudo systemctl restart crous-bot.service`
sans mot de passe (règle `sudoers` dédiée), ou adaptez le script pour utiliser
`docker compose restart` si vous déployez via Docker.

## 🧪 Debug / tests

- Mettez `HEADLESS=false` pour observer le navigateur en action.
- Mettez `LOG_LEVEL=DEBUG` pour des logs plus détaillés (nombre d'annonces par page, etc.).
- Vérifiez `screenshots/` après toute erreur pour voir l'état réel de la page au moment du problème.

## 🔧 Maintenance

Le site du CROUS peut évoluer (mise en page, formulaire de connexion). Le
scraper est conçu pour être résilient (sélecteurs basés sur la structure
sémantique — liens vers `/accommodations/<id>` — plutôt que sur des classes
CSS), mais en cas de dysfonctionnement :
1. Consultez `logs/bot.log` et les captures dans `screenshots/`.
2. Ajustez les sélecteurs concernés dans `scraper.py`.
