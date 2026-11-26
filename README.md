# Contrôle de l'écran Ajazz AKP02

Ce projet pilote l'écran USB Ajazz AKP02 (9,2 pouces, 1920×462) sans le logiciel AJAZZ CRAFT et sans toucher au firmware. Le protocole est décrit dans [PROTOCOLE.md](PROTOCOLE.md).

Le logiciel AJAZZ CRAFT ne doit pas tourner en même temps, sinon les deux programmes se disputent l'écran.

## Utiliser AKP02.exe

1. Télécharge `AKP02.exe` depuis la page des versions (Releases) du dépôt.
2. Range-le dans un dossier à toi, par exemple `Documents\AKP02`. Il y créera `config`, `cache` et `logs` : le dossier est portable, et la configuration survit aux nouvelles versions de l'exe.
3. Lance-le. La fenêtre de configuration s'ouvre la première fois, puis l'application vit près de l'horloge et se lance au démarrage de Windows (réglable dans l'onglet Général).

L'exe ne demande pas Python. Windows SmartScreen peut le signaler comme inconnu, puisqu'il n'est pas signé : « Informations complémentaires », puis « Exécuter quand même ».

## Application

`akp02_app.pyw` se lance au démarrage de Windows et se place dans la zone de notification, près de l'horloge. Elle affiche ensuite le mode choisi et retrouve l'écran tout seul s'il est débranché puis rebranché.

- **Double-clic sur l'icône**, ou le raccourci `AKP02.lnk` du dossier : ouvre la fenêtre de configuration.
- **Clic droit sur l'icône** : change de mode directement, ou quitte l'application.
- **Fenêtre de configuration** (thème sombre) : un aperçu en direct de ce qu'affiche l'écran, puis cinq onglets.
  - **Affichage** : le mode (widgets, salon vocal Discord, tableau de bord, image, animation, démo, écran éteint) et la luminosité, appliquée immédiatement.
  - **Widgets** : la disposition se modifie directement sur une grille, qui est l'aperçu de l'écran.
    - **Clic** : choisir un widget et afficher ses réglages.
    - **Glisser** : le placer avant ou après un autre widget ; un trait bleu montre où il ira.
    - **Poignées bleues** : celle du bord droit règle la largeur en colonnes, celle du bord bas la hauteur.
    - **Clic droit** : largeur, hauteur, dupliquer, retirer. **Suppr** retire le widget choisi.
    - La liste en dessous permet les mêmes réglages.

    Principe de la grille : deux rangées. On ajoute, retire et déplace les widgets, et on règle leur largeur en colonnes, leur hauteur (1 rangée ou 2) et leurs options ; un aperçu vivant suit chaque changement. Chaque widget se place au premier endroit libre en partant de la gauche, rangée du haut d'abord, ce qui comble les trous. Les colonnes se partagent la largeur de l'écran. En une seule rangée, chaque widget passe en présentation compacte.
  - **Image et animation** : les fichiers et leur cadrage.
  - **Discord** : les identifiants de l'application, et un bouton pour oublier l'autorisation.
  - **Général** : le lancement au démarrage de Windows, le journal, le dossier du programme et un bouton pour quitter.
  - Le bouton **Appliquer** enregistre et relance le mode ; **Fermer** cache la fenêtre sans arrêter l'application.

## Widgets

| Widget | Contenu | Options |
|---|---|---|
| Horloge | heure, date, semaine | secondes |
| Processeur | occupation, courbe sur une minute, fréquence | |
| Carte graphique | occupation, courbe, mémoire vidéo (toutes marques, par les compteurs de Windows) | |
| Mémoire | occupation, mémoire utilisée | |
| Réseau | débits descendant et montant, courbe | |
| Disques | place libre par lecteur | |
| Média en cours | titre, artiste, progression (Spotify, navigateur, tout lecteur Windows) | pochette (cachée par défaut) |
| Météo | temps actuel et trois jours si la carte est large (Open-Meteo, sans clé) | ville |
| Salon vocal Discord | avatars, qui parle, micros coupés | |
| Partage d'écran Discord | la vidéo du partage que tu regardes dans Discord, environ 5 images par seconde ; visible seulement pendant un partage | |
| Calendrier | le mois en cours | |
| Texte | un texte libre, ajusté à la carte | texte |
| Star Citizen · auto | le vaisseau quand tu es assis aux commandes et que le jeu le décrit, le personnage sinon | adresse du jeu |
| Star Citizen · vaisseau | nom, vitesse, altitude, cap, hydrogène, quantique, boost, facteur G, modes de vol, train, armes, contre-mesures, voyants PWR à MISL | adresse du jeu |
| Star Citizen · personnage | santé, oxygène, nourriture, eau, pouls, températures, gravité, radiations, solde aUEC, derniers événements | adresse du jeu |

## Partage d'écran Discord

Le RPC de Discord ne dit rien des partages d'écran. Le widget passe donc par l'accessibilité de Windows (UI Automation), qui lit l'interface de Discord. Toutes les 2 s, il cherche dans les fenêtres de Discord le bouton « Arrêter de regarder » et le nom du diffuseur (« Écran de … »). Il en tire aussi la position de la vignette vidéo, et ne capture que cette vignette, par `PrintWindow` (`wincapture.py`). Le reste de la fenêtre, les messages par exemple, n'est jamais copié.

- Il faut **regarder** le partage dans Discord, de préférence dans la fenêtre d'appel détachée. La capture fonctionne même si cette fenêtre est recouverte par une autre, mais pas si elle est réduite.
- Un partage terminé (« Ce stream est terminé ») compte comme absent.
- **Partage non ouvert** : Discord n'envoie pas la vidéo à qui ne regarde pas, il n'y a donc rien à capturer. Le widget affiche alors « X partage son écran ». Encore faut-il que la vue d'appel soit affichée quelque part : la fenêtre d'appel détachée, ou le salon vocal ouvert dans la fenêtre principale. Sur une conversation privée, Discord ne montre rien du partage.
- **Ouvrir les partages tout seul** : c'est une option du widget, désactivée par défaut. L'application clique alors elle-même sur « Regarder le stream », et les autres te voient parmi les spectateurs. Elle ne le fait qu'une fois par partage : si tu le fermes, elle ne le rouvre pas.
- Les listes de messages de Discord ne sont jamais parcourues.
- Les libellés reconnus sont ceux de Discord en français et en anglais.

## Star Citizen

Depuis la version 4.10.201, Star Citizen contient un service officiel de télémétrie : `sc.game.telemetry.v1.GameTelemetryService`, en gRPC, que le jeu héberge sur `127.0.0.1:2942`. Il est pensé pour les cockpits maison et les écrans externes.

- **Définitions** : elles ne sont pas livrées avec ce projet. Ce sont des descripteurs protobuf intégrés à `StarCitizen.exe`. Au premier usage, l'application les extrait de ton jeu installé (`sc_telemetry/extract_proto.py`, moins d'une seconde) et les garde dans `cache\sc_telemetry`. Elle les extrait de nouveau quand le jeu est mis à jour. Le jeu est cherché par son processus, sinon dans `<lecteur>:\Program Files\Roberts Space Industries\StarCitizen\LIVE` et les emplacements voisins ; la variable `SC_EXE` permet d'indiquer un autre chemin. Pour lire les définitions : `python -I sc_telemetry\extract_proto.py "<chemin>\StarCitizen.exe"`.
- **Activation** : bouton **Activer** de l'onglet Général. Il pose la variable d'environnement utilisateur `GRPC_CLIENT_SERVER_ENABLED=true`, qui correspond au réglage `grpc.client.server.enabled` du jeu. Quitte ensuite complètement le lanceur RSI, depuis la zone de notification, puis relance-le. Ce réglage a été trouvé dans l'exécutable du jeu ; il n'est pas encore documenté par CIG.
- **Bascule automatique** : quand `StarCitizen.exe` démarre, l'écran passe sur le mode **Star Citizen**. Il revient au mode habituel quand le jeu se ferme. Cette bascule se règle dans l'onglet Général. Le mode Star Citizen a sa propre disposition, réglée dans l'onglet Widgets sous « Star Citizen (pendant le jeu) ». Par défaut, elle affiche Star Citizen · auto en 4 × 2, l'horloge et Discord. Choisir un autre mode pendant la partie l'emporte jusqu'au lancement suivant.
- **Essai sans le jeu** : `python sc_telemetry\fake_server.py` simule 15 s aux commandes puis 15 s à pied, en boucle.
- **Vérifié le 23/11** : avec le jeu lancé, le flux arrive environ 17 fois par seconde. À pied, il ne contient que la partie personnage. Aux commandes d'un MPUV posé, il contient aussi le vaisseau et les armes, et la bascule passe au vaisseau. Le jeu donne la classe du vaisseau (`ARGO_MPUV_Transport`), pas son nom commercial : le widget en tire le modèle et le constructeur. Les carburants valaient 0 moteurs coupés, d'où l'affichage « — ».
- Quand le jeu est fermé, les widgets affichent « En attente du jeu ». S'il tourne sans ouvrir le service, ils affichent « Télémétrie injoignable ».

Les widgets liés à une application ne s'affichent à l'écran que si elle est ouverte, et la grille se resserre sans eux. Discord dépend de Discord.exe, les widgets Star Citizen de StarCitizen.exe, et Média en cours d'un lecteur actif. Si tous les widgets sont masqués, l'écran affiche l'heure. L'aperçu de l'éditeur, lui, les montre tous.

Les emojis sont dessinés en couleur avec la police emoji de Windows. Les lettres « décorées » d'Unicode (𝐋𝐔𝐗) sont ramenées à des lettres ordinaires. Les noms de serveur et de salon Discord perdent leurs emojis ; ceux des membres les gardent.

Pour ajouter un widget, il suffit d'écrire une fonction `w_nom(c, src)` dans `widgets.py` et de l'inscrire dans `CATALOG`. Si elle a besoin de données, une source s'ajoute dans `sources.py`.

Le démarrage automatique passe par la valeur `AKP02` de `HKCU\Software\Microsoft\Windows\CurrentVersion\Run`. L'application la remet en état à chaque lancement, selon la case. Un second lancement ne crée pas de doublon : il ouvre la fenêtre de l'exemplaire déjà lancé.

Fichiers :
- les réglages sont dans `config\settings.json` ;
- le journal est dans `logs\akp02.log`.

Quand on quitte l'application, l'appareil revient sur son écran d'origine au bout d'une quinzaine de secondes. C'est son chien de garde.

## Panneau Discord

Le panneau lit Discord par son RPC local, celui qu'utilise l'incrustation StreamKit. Il suit tout seul le salon où tu te trouves, sur un serveur comme en appel privé. Il ne rejoint rien et n'envoie aucun message.

Il faut une fois pour toutes une application Discord à toi :

1. Sur https://discord.com/developers/applications, crée une application (par exemple « AKP02 »).
2. Dans **OAuth2**, ajoute la redirection `http://localhost`, puis copie le **Client ID** et le **Client Secret**.
3. Colle-les dans la fenêtre de configuration, puis clique sur **Appliquer**. Ils sont enregistrés dans `config\discord.json`.
4. La première fois, Discord affiche une fenêtre d'autorisation : accepte-la.

Le jeton obtenu est gardé dans `config\discord-token.json` et se renouvelle tout seul. Les avatars sont mis en cache dans `cache\avatars`. `.gitignore` exclut ces fichiers, `config\discord.json` et les journaux, parce que certains contiennent des secrets. Tant que l'application Discord n'est pas validée par Discord, ce RPC ne fonctionne que pour son propriétaire et pour les testeurs qui y sont ajoutés.

Rien n'est rangé dans `%APPDATA%` ni dans le registre depuis le bureau Claude. C'est une application Windows empaquetée : ce que ses programmes y écrivent est redirigé dans son propre dossier. L'application, elle, lancée par l'Explorateur ou au démarrage, écrit dans le vrai registre.

## Depuis les sources

Avec Python 3.12 :

```powershell
py -3.12 -m venv .venv
```

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

```powershell
.\.venv\Scripts\pythonw.exe akp02_app.pyw --config
```

Construire l'exe (`dist\AKP02.exe`, un seul fichier, sans console) :

```powershell
.\.venv\Scripts\python.exe -m pip install pyinstaller
```

```powershell
.\.venv\Scripts\pyinstaller.exe AKP02.spec --noconfirm --clean
```

Les chemins passent par `paths.py`. Depuis les sources, config, cache et journaux sont dans le dossier du projet ; dans l'exe, ils sont à côté de `AKP02.exe`, et les ressources (icône, définitions Star Citizen) sont intégrées à l'exe.

## Ligne de commande

```powershell
.\.venv\Scripts\python.exe akp02ctl.py tableau --luminosite 80
```

| Commande | Effet |
|---|---|
| `version` | affiche la version du firmware |
| `luminosite 70` | règle la luminosité (0 à 100) |
| `image photo.jpg [--ajuster Recadrer\|Ajuster\|Étirer]` | affiche une image ; elle reste après la fin du programme |
| `animation anim.gif` | joue un GIF ou un WebP animé en boucle |
| `widgets` | la disposition de widgets enregistrée dans `config\settings.json` |
| `tableau` | heure, date, processeur, mémoire et réseau actualisés chaque seconde |
| `discord` | membres du salon vocal Discord où tu es, en direct |
| `demo` | le panneau vocal avec des membres simulés |

Les modes qui tournent s'arrêtent par Ctrl+C. Quitte l'application avant de t'en servir, sinon les deux programmes se disputent l'écran.

## Bibliothèque

```python
from PIL import Image
from akp02 import AKP02

with AKP02() as ecran:                      # réveille l'écran et entretient la connexion
    ecran.brightness(80)
    ecran.clear_base()                      # efface l'écran d'origine de l'appareil
    ecran.show(Image.open("fond.png"), fit="cover")
    ecran.update(Image.new("RGB", (300, 100), "red"), x=50, y=40)   # colle un morceau, renvoie l'écran entier
```

`AKP02(keepalive=False)` n'envoie ni réveil ni maintien. C'est utile pour une image ponctuelle qui doit rester affichée. Chaque mode de `modes.py` est une fonction `mode(ecran, stop, réglages, statut)` ; pour en ajouter un, il suffit de l'inscrire dans `MODES`.
