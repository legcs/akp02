# Protocole de l'Ajazz AKP02

Ce protocole a été relevé et vérifié sur l'appareil le 23/11/2026, avec le firmware `V25.AKP02.02.011`. Le format de la commande `DRA` vient du relevé libre [deonspengler/akp02](https://github.com/deonspengler/akp02) (MPL-2.0). Tout le reste a été confirmé à l'œil sur l'écran.

## Appareil

| Élément | Valeur |
|---|---|
| USB | VID `0x0300`, PID `0x3017`, puce HotSpot (« HOTSPOTEKUSB HID DEMO ») |
| Classe | HID fournisseur (page `0xFFA0`), sans identifiant de rapport |
| Rapports | sortie 1024 octets, entrée 512 octets, pas de rapport de fonction |
| Écran | 1920×462 en paysage ; le tampon interne est en portrait, 462×1920 |
| Entrées | aucune touche ni molette : l'appareil n'envoie rien de lui-même |

Avec hidapi, chaque écriture fait 1025 octets : un `0x00` (identifiant de rapport vide) suivi des 1024 octets du rapport, complétés par des zéros.

## Commandes courtes

Une commande courte s'écrit `"CRT" 00 00 <nom> 00 00 <paramètres>` et occupe un seul rapport.

| Nom | Paramètres | Effet constaté |
|---|---|---|
| `DIS` | — | Allume l'écran et passe en mode piloté. À partir de là, il faut un `CONNECT` au moins toutes les ~10 s, sinon l'appareil redémarre au bout d'environ 14 s (débranchement USB puis retour sur son écran d'origine). |
| `CONNECT` | — | Maintient la connexion (envoyé toutes les 4 s par la bibliothèque). |
| `LIG` | 1 octet, 0 à 100 | Règle la luminosité. Après `DIS`, l'appareil revient à 80. |
| `HAN` | — | Éteint l'écran. |
| `STP` | — | Valide une image envoyée. |
| `VER` | — | Prépare la version. On la lit ensuite par GET_REPORT (`get_input_report(0, 513)`), qui renvoie `V25.AKP02.02.011`. |

Sans `DIS`, le chien de garde ne démarre pas. Une image envoyée reste alors affichée après la fin du programme, ce qui a été vérifié pendant 30 s.

Les commandes des pavés de touches Mirabox (`BAT`, image par touche) ne donnent rien sur cet appareil. `CLE` (`"CRT" 00 00 "CLE" 00 00 00 FF` puis `STP`) efface l'écran d'origine. Les programmes qui tournent l'envoient au démarrage.

## Image : `DRA`

On envoie un en-tête de 32 octets immédiatement suivi du JPEG. Le tout est découpé en rapports de 1024 octets, puis on envoie un rapport `STP`.

| Octets | Contenu |
|---|---|
| 0-7 | `"CRT" 00 00 "DRA"` |
| 8-11 | longueur totale, u32 gros-boutiste = taille du JPEG + `0x20` |
| 12 | `0xB1` (sens inconnu, toujours cette valeur) |
| 13-14 | largeur, u16 gros-boutiste |
| 15-16 | hauteur, u16 gros-boutiste |
| 17-18 | x, u16 gros-boutiste |
| 19-20 | y, u16 gros-boutiste |
| 21-31 | zéros |

- **Plein écran** : les quatre champs de géométrie valent 0. Le JPEG fait 462×1920 : c'est l'image paysage tournée de 90° dans le sens horaire (`ROTATE_270` dans PIL). Le sous-échantillonnage est 4:4:4.
- **Zone partielle** : à éviter. Après une zone partielle, l'appareil réaffiche son menu d'origine tout autour de la zone ; c'est le cas même après `CLE`. Les images plein écran, elles, le masquent entièrement. La bibliothèque renvoie donc l'écran entier par défaut (`update(..., partial=False)`). Pour mémoire, la géométrie d'une zone est donnée en coordonnées du tampon portrait. Une zone paysage `(x, y, l, h)` devient `(462 − y − h, x, h, l)`. Le x du tampon doit être un multiple de 8, sinon les couleurs se décalent. La bibliothèque agrandit la zone vers le bas pour respecter cet alignement et attend 10 ms avant chaque zone.
- **Débit mesuré** : environ 70 images plein écran par seconde côté envoi, avec des JPEG de 32 Ko en moyenne. Ce débit ne prouve pas que chaque image soit réellement affichée.

## Notes

- Le logiciel officiel s'appelle AJAZZ CRAFT (MiraBox Craft). Il nomme l'appareil « D92 », modèle « 20GBA9901 ».
- Aucune écriture du firmware ni de la mémoire de démarrage n'est nécessaire. La commande de logo de démarrage des autres modèles (`LOG`) n'a pas été essayée, parce qu'elle écrit en mémoire permanente.
