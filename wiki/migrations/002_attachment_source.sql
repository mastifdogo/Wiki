-- Where an attachment was downloaded from, if it came from the web.
ALTER TABLE attachments ADD COLUMN source_url TEXT NOT NULL DEFAULT '';
