# Consignes pour travailler sur ce dépôt

Avant toute modification, lire le [cahier des charges](https://github.com/nidobyte-fr/.github/blob/main/CAHIER_DES_CHARGES.md) commun aux apps Nidobyte et s'y conformer. En cas de désaccord entre une demande et ce document, le signaler au mainteneur avant de coder.

- Travailler sur `dev`. `main` ne reçoit que des pull requests, avec l'accord du mainteneur.
- Un nouveau numéro de version envoyé sur `dev` **publie** l'image et la version : le changer seulement avec l'accord du mainteneur. Il est dans `app/__init__.py`, `docker-compose.yml` et `CHANGELOG.md`.
- Une fois la version publiée, mettre à jour la fiche dans [hassio-addons](https://github.com/nidobyte-fr/hassio-addons) : numéro et copie du changelog.
- L'app ne dépend d'aucun de ses emballages, et reste utilisable sans Home Assistant.
- Avant de pousser : `python -m pytest tests`.
- Textes en français, sans tiret cadratin, sans référence à une installation personnelle ni à une conversation.
