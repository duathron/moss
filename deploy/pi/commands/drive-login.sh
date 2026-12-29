# shellcheck shell=bash
# sudo mossd drive login: from now on the encrypted backups go into the Google Drive of the moss account too. Its login
# lies in a folder of its own, seen only by the upload (docs/backup.md, step 6).
nur_offen
KALENDER=$DATEN/kalender/.config/moss/google-client.json
EIGEN=$DATEN/drive/.config/moss
[[ -f $KALENDER ]] || halt "Zuerst die Datei von Google ablegen: sudo mossd set google-client FILE (docs/calendar.md, Schritt 2)"
install -d -o moss -g moss -m 0700 "$DATEN/drive"
als upload -- /bin/mkdir -p "$EIGEN"
als calendar -- /bin/cat "$KALENDER" | ablegen upload "$EIGEN/google-client.json"
moss upload moss.drive --login --port 8765
systemctl start --no-block moss-upload.service
sag "Die Sicherungen gehen jetzt zum ersten Mal hinauf. In einer Minute zeigt 'sudo mossd status', ob es geklappt hat.
Sieh auch selbst nach: Im Drive des moss-Kontos liegt dann der Ordner moss-Sicherungen. Liegt er dort nicht, war es das
falsche Konto: docs/backup.md, Schritt 6."
