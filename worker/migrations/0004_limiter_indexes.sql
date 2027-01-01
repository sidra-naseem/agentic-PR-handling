CREATE INDEX IF NOT EXISTS ix_ratehits_key_at ON RateHits (Key, At);
CREATE INDEX IF NOT EXISTS ix_loginfailures_key_at ON LoginFailures (Key, At);
CREATE INDEX IF NOT EXISTS ix_authevents_at ON AuthEvents (At);
