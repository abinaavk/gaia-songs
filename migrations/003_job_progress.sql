-- Processing jobs report what they are doing, so a slow or stuck job can be told apart.
ALTER TABLE upload_jobs ADD COLUMN progress REAL;
ALTER TABLE upload_jobs ADD COLUMN stage TEXT;
ALTER TABLE upload_jobs ADD COLUMN heartbeat_at REAL;
