# DIAG2PRO — Nettoyeur de base ECU

Application Windows locale qui **déplace** (jamais ne supprime) les fichiers
à problème / à vérifier d'une base `Original / Stage 1 / 2 / 3` vers un dossier
de quarantaine `_A_VERIFIER_DIAG2PRO`, rangé par motif, avec aperçu et journal.

- **100 % local** : aucune donnée n'est envoyée sur Internet.
- **Réversible** : les fichiers sont déplacés, pas supprimés.
- Motifs : `PROBLEMES` (mal apparié, mauvaise taille, sans modif, sans original, corrompu),
  `DOUBLONS`, `ORIGINAL_SEUL`, `NON_RECONNU`.

## Utilisation
1. Lancer `DIAG2PRO-Nettoyeur.exe`.
2. Choisir le dossier de la base.
3. Lire l'aperçu (rien n'est déplacé à ce stade).
4. Cliquer « Déplacer vers la quarantaine » → confirmer.
5. Un journal `.csv` liste tout ce qui a été déplacé.

## Obtenir l'exe (compilation cloud)
La compilation tourne sur GitHub Actions (`windows-latest` + PyInstaller) et
publie l'exe sur la branche `exe-output`.
