-- Backups go only to an NFS export now. An install that used the folder
-- mounted at /backup becomes "not set up": its NFS fields, typed in but never
-- used or tested, are cleared rather than started on, and Settings → Backups
-- and `wiki doctor` say plainly that no backups are being made.
UPDATE backup_place SET server = '', export = '' WHERE mode <> 'nfs';
UPDATE backup_place SET mode = 'nfs';
