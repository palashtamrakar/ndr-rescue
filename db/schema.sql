-- Runs at every start, so every statement must be safe to repeat.
-- Only ever add columns: a rollback must still work with this schema.

CREATE TABLE IF NOT EXISTS tenant (
  ref text PRIMARY KEY,                                      -- keyed hash of the TMS key
  key_encrypted bytea NOT NULL,
  mode text NOT NULL CHECK (mode IN ('live','eval','demo')),
  poll boolean NOT NULL DEFAULT false,
  created_at timestamptz NOT NULL DEFAULT now());

ALTER TABLE tenant ADD COLUMN IF NOT EXISTS held_until timestamptz;      -- the TMS said 429: no call before this
ALTER TABLE tenant ADD COLUMN IF NOT EXISTS refused_at timestamptz;      -- the TMS refused this key, and since when

CREATE TABLE IF NOT EXISTS ndr_event (
  id uuid PRIMARY KEY,
  tenant_ref text NOT NULL REFERENCES tenant,
  ndr_id text NOT NULL,
  awb text NOT NULL,
  brand text, reason_code text, courier_remark text, attempt_no int,
  attempted_at timestamptz NOT NULL,
  payment_mode text, cod_amount int, item_name text,
  customer_name text, phone_hash text, phone_last4 text,     -- the full number is never stored
  preferred_language text, address jsonb,
  seen_via text NOT NULL,                                    -- poll | webhook | eval | seed
  seen_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (tenant_ref, ndr_id));
CREATE INDEX IF NOT EXISTS ndr_event_phone ON ndr_event (phone_hash);   -- one person, several parcels

CREATE TABLE IF NOT EXISTS conversation (
  id uuid PRIMARY KEY,
  ndr_event_id uuid NOT NULL REFERENCES ndr_event,
  tenant_ref text NOT NULL, awb text NOT NULL, mode text NOT NULL,
  public_token text NOT NULL UNIQUE,                         -- customer link, cannot be guessed
  phase text NOT NULL DEFAULT 'NEW', desk_reason text,
  owner text NOT NULL DEFAULT 'bot',                         -- bot | human:<name>
  owner_epoch int NOT NULL DEFAULT 0,
  suppressed boolean NOT NULL DEFAULT false,                 -- opted out
  stop_requested_at timestamptz,                             -- STOP pop-up is waiting for the operator
  stop_override_by text, stop_override_at timestamptz,       -- the operator chose to keep chatting
  stop_check boolean NOT NULL DEFAULT false,                 -- maybe STOP: silent until a person looks
  language text NOT NULL DEFAULT 'en',
  open_question jsonb, current_proposal_id uuid,
  draft jsonb NOT NULL DEFAULT '{}', unsure_count int NOT NULL DEFAULT 0,
  shipment jsonb, shipment_at timestamptz,                   -- last TMS read
  lease_owner text, lease_until timestamptz,
  created_at timestamptz NOT NULL DEFAULT now(),
  first_contact_at timestamptz, last_customer_message_at timestamptz, reminder_sent_at timestamptz,
  outcome text CHECK (outcome IN ('booked','returned')), resolved_at timestamptz);
CREATE UNIQUE INDEX IF NOT EXISTS one_live_chat ON conversation (ndr_event_id) WHERE mode = 'live';
CREATE INDEX IF NOT EXISTS conversation_phase ON conversation (phase, created_at);
CREATE INDEX IF NOT EXISTS conversation_awb ON conversation (tenant_ref, awb);

CREATE TABLE IF NOT EXISTS message (
  id uuid PRIMARY KEY,
  conversation_id uuid NOT NULL REFERENCES conversation,
  seq int NOT NULL,
  sender text NOT NULL,                                      -- customer | bot | human:<name>
  body text NOT NULL, template_id text, language text, options jsonb,
  client_id text, returned_at timestamptz,                   -- when a test hook returned it
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (conversation_id, seq), UNIQUE (conversation_id, client_id));
ALTER TABLE message ADD COLUMN IF NOT EXISTS seen_seq int;   -- the newest of our messages that the customer's page showed
CREATE UNIQUE INDEX IF NOT EXISTS one_stop_reply ON message (conversation_id) WHERE template_id = 'opt_out_done';

CREATE TABLE IF NOT EXISTS proposal (
  id uuid PRIMARY KEY,
  conversation_id uuid NOT NULL REFERENCES conversation,
  version int NOT NULL,
  op text NOT NULL CHECK (op IN ('reattempt','address','payment_mode','rto')),
  payload jsonb NOT NULL,
  source text NOT NULL CHECK (source IN ('customer','operator')),
  status text NOT NULL CHECK (status IN ('read_back','confirmed','committed','superseded','void')),
  readback_seq int, confirmed_by text,                       -- message:<seq> | operator:<name>
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (conversation_id, version));
CREATE UNIQUE INDEX IF NOT EXISTS one_current_proposal ON proposal (conversation_id)
  WHERE status IN ('read_back','confirmed');

CREATE TABLE IF NOT EXISTS tms_write (
  id uuid PRIMARY KEY,
  tenant_ref text NOT NULL,
  conversation_id uuid NOT NULL REFERENCES conversation,
  proposal_id uuid UNIQUE REFERENCES proposal,
  awb text NOT NULL,
  op text NOT NULL CHECK (op IN ('reattempt','address','payment_mode','rto','opt_out')),
  revision int NOT NULL,
  idem_key uuid NOT NULL UNIQUE,                             -- random, saved before the first call
  body jsonb NOT NULL,                                       -- never changes
  baseline jsonb,                                            -- TMS timeline before the write
  state text NOT NULL CHECK (state IN
    ('prepared','sending','unknown','needs_human','succeeded','rejected','cancelled')),
  attempts int NOT NULL DEFAULT 0, response jsonb, error_code text,
  proof text CHECK (proof IN ('response','same_key_replay','read_back')),
  owner_epoch int NOT NULL, lease_until timestamptz,
  created_at timestamptz NOT NULL DEFAULT now(), settled_at timestamptz,
  UNIQUE (tenant_ref, awb, op, revision),
  CHECK (op = 'opt_out' OR proposal_id IS NOT NULL));
-- One unsettled write per shipment. Opt-out is left out, so STOP is never blocked.
CREATE UNIQUE INDEX IF NOT EXISTS one_open_write ON tms_write (tenant_ref, awb)
  WHERE op <> 'opt_out' AND state IN ('prepared','sending','unknown','needs_human');
CREATE INDEX IF NOT EXISTS tms_write_conversation ON tms_write (conversation_id);

ALTER TABLE tms_write ADD COLUMN IF NOT EXISTS unsure_at timestamptz;   -- the last try that may still arrive

CREATE TABLE IF NOT EXISTS job (
  id uuid PRIMARY KEY,
  conversation_id uuid REFERENCES conversation, write_id uuid REFERENCES tms_write, tenant_ref text,
  kind text NOT NULL,
  priority int NOT NULL DEFAULT 5,                           -- 0 runs first
  run_at timestamptz NOT NULL,
  state text NOT NULL DEFAULT 'waiting' CHECK (state IN ('waiting','running','done','cancelled','failed')),
  lease_until timestamptz, tries int NOT NULL DEFAULT 0);
CREATE UNIQUE INDEX IF NOT EXISTS one_reminder_ever ON job (conversation_id) WHERE kind = 'reminder';
CREATE UNIQUE INDEX IF NOT EXISTS one_waiting_job ON job (conversation_id, kind)
  WHERE state = 'waiting' AND write_id IS NULL AND conversation_id IS NOT NULL;
CREATE UNIQUE INDEX IF NOT EXISTS one_poll_job ON job (tenant_ref, kind) WHERE kind IN ('poll_latest','poll_sweep');
CREATE INDEX IF NOT EXISTS job_due ON job (run_at) WHERE state IN ('waiting','running');
CREATE INDEX IF NOT EXISTS job_failed ON job (run_at) WHERE state = 'failed';

CREATE TABLE IF NOT EXISTS note (                            -- small facts about this installation, such as last_poll
  name text PRIMARY KEY, value text NOT NULL, at timestamptz NOT NULL);

CREATE TABLE IF NOT EXISTS opt_out (
  scope_key text PRIMARY KEY, conversation_id uuid,
  created_at timestamptz NOT NULL DEFAULT now(), tms_confirmed_at timestamptz);

CREATE TABLE IF NOT EXISTS api_call (                        -- the last minute of TMS calls, for the rate limit
  id bigserial PRIMARY KEY, tenant_ref text NOT NULL, called_at timestamptz NOT NULL);
CREATE INDEX IF NOT EXISTS api_call_recent ON api_call (tenant_ref, called_at);

CREATE TABLE IF NOT EXISTS event (                           -- the timeline. Rows are only added
  id bigserial PRIMARY KEY, conversation_id uuid REFERENCES conversation, awb text,
  kind text NOT NULL, actor text, detail jsonb NOT NULL DEFAULT '{}',
  at timestamptz NOT NULL DEFAULT now());
CREATE INDEX IF NOT EXISTS event_awb ON event (awb, at);
CREATE INDEX IF NOT EXISTS event_conversation ON event (conversation_id, at);

CREATE TABLE IF NOT EXISTS handoff (
  id uuid PRIMARY KEY, conversation_id uuid NOT NULL REFERENCES conversation, reason text NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(), taken_at timestamptz, taken_by text, closed_at timestamptz);
CREATE UNIQUE INDEX IF NOT EXISTS one_open_handoff ON handoff (conversation_id) WHERE closed_at IS NULL;

-- The override report for managers. One row each time an operator kept chatting after a STOP.
-- Never deleted by the clean-up job, and no part of the app may change anything but the two review fields.
CREATE TABLE IF NOT EXISTS stop_override (
  id uuid PRIMARY KEY, conversation_id uuid NOT NULL REFERENCES conversation,
  awb text NOT NULL, mode text NOT NULL,
  operator text NOT NULL,                                    -- human:<name>
  stop_at timestamptz NOT NULL, override_at timestamptz NOT NULL,
  reviewed_at timestamptz, reviewed_by text);
CREATE INDEX IF NOT EXISTS stop_override_time ON stop_override (override_at);

-- A manager took back an opt-out, because the customer said it was a mistake. One row each time, never deleted by the
-- clean-up job. The courier system keeps its own STOP, so from then on only people write about this parcel.
CREATE TABLE IF NOT EXISTS stop_undo (
  id uuid PRIMARY KEY, conversation_id uuid NOT NULL REFERENCES conversation,
  tenant_ref text NOT NULL, awb text NOT NULL, mode text NOT NULL,
  manager text NOT NULL, reason text NOT NULL,               -- human:<name>, and why in their words
  stop_at timestamptz, stopped_by text, undone_at timestamptz NOT NULL);
CREATE INDEX IF NOT EXISTS stop_undo_parcel ON stop_undo (tenant_ref, awb);

-- What colleagues write to each other about a chat. The customer never sees it. Phone numbers are hidden before saving.
CREATE TABLE IF NOT EXISTS desk_note (
  id uuid PRIMARY KEY, conversation_id uuid NOT NULL REFERENCES conversation,
  author text NOT NULL, body text NOT NULL, created_at timestamptz NOT NULL);
CREATE INDEX IF NOT EXISTS desk_note_chat ON desk_note (conversation_id, created_at);

-- Who logged in to the desk, and who may not. An address is typed at login and proves nothing.
CREATE TABLE IF NOT EXISTS desk_person (
  email text PRIMARY KEY, admin boolean NOT NULL DEFAULT false, blocked boolean NOT NULL DEFAULT false,
  last_login_at timestamptz, changed_by text, changed_at timestamptz);

-- May operators override a STOP? The newest row decides, and no row means no. Only a manager adds rows.
CREATE TABLE IF NOT EXISTS override_switch (
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  allowed boolean NOT NULL, changed_by text NOT NULL, changed_at timestamptz NOT NULL);

-- Overrides are kept for good. The database itself refuses to change them: only the review may be filled in, once.
CREATE OR REPLACE FUNCTION keep_forever() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF TG_OP = 'UPDATE' AND TG_TABLE_NAME = 'stop_override' THEN
    IF OLD.reviewed_at IS NULL AND to_jsonb(NEW) - 'reviewed_at' - 'reviewed_by'
         = to_jsonb(OLD) - 'reviewed_at' - 'reviewed_by' THEN
      RETURN NEW;
    END IF;
  END IF;
  IF TG_OP = 'TRUNCATE' AND current_setting('app.empty_all', true) = 'on' THEN  -- the demo data and the tests start anew
    RETURN NULL;
  END IF;
  RAISE EXCEPTION 'rows of % are never changed or deleted', TG_TABLE_NAME;
END $$;
CREATE OR REPLACE TRIGGER stop_override_kept BEFORE UPDATE OR DELETE ON stop_override
  FOR EACH ROW EXECUTE FUNCTION keep_forever();
CREATE OR REPLACE TRIGGER override_switch_kept BEFORE UPDATE OR DELETE ON override_switch
  FOR EACH ROW EXECUTE FUNCTION keep_forever();
CREATE OR REPLACE TRIGGER stop_override_not_emptied BEFORE TRUNCATE ON stop_override
  FOR EACH STATEMENT EXECUTE FUNCTION keep_forever();
CREATE OR REPLACE TRIGGER override_switch_not_emptied BEFORE TRUNCATE ON override_switch
  FOR EACH STATEMENT EXECUTE FUNCTION keep_forever();

CREATE OR REPLACE TRIGGER stop_undo_kept BEFORE UPDATE OR DELETE ON stop_undo
  FOR EACH ROW EXECUTE FUNCTION keep_forever();
CREATE OR REPLACE TRIGGER stop_undo_not_emptied BEFORE TRUNCATE ON stop_undo
  FOR EACH STATEMENT EXECUTE FUNCTION keep_forever();

-- The daily clean-up deletes from the chat outwards. Without these it reads a whole table for each chat.
CREATE INDEX IF NOT EXISTS job_conversation ON job (conversation_id);
CREATE INDEX IF NOT EXISTS job_write ON job (write_id);
CREATE INDEX IF NOT EXISTS proposal_conversation ON proposal (conversation_id);
CREATE INDEX IF NOT EXISTS handoff_conversation ON handoff (conversation_id);
CREATE INDEX IF NOT EXISTS stop_override_conversation ON stop_override (conversation_id);
CREATE INDEX IF NOT EXISTS conversation_ndr ON conversation (ndr_event_id);

-- Audio calls from the customer's page. No sound is ever stored. `offer` and `answer` hold network addresses, so
-- they are emptied when the call ends.
CREATE TABLE IF NOT EXISTS voice_call (
  id uuid PRIMARY KEY, conversation_id uuid NOT NULL REFERENCES conversation,
  state text NOT NULL CHECK (state IN ('ringing','live','ended')),
  offer text, answer text, answered_by text,                 -- human:<name>
  started_at timestamptz NOT NULL, answered_at timestamptz, ended_at timestamptz, ended_why text,
  customer_seen_at timestamptz NOT NULL, operator_seen_at timestamptz);
CREATE UNIQUE INDEX IF NOT EXISTS one_open_call ON voice_call (conversation_id) WHERE state <> 'ended';
CREATE INDEX IF NOT EXISTS voice_call_conversation ON voice_call (conversation_id, started_at);

CREATE TABLE IF NOT EXISTS message_reading (                 -- one row per customer message, no text
  message_id uuid PRIMARY KEY REFERENCES message, conversation_id uuid NOT NULL REFERENCES conversation,
  created_at timestamptz NOT NULL DEFAULT now(),
  model_version text, rules_version text, asked_kind text, asked_act text,
  language text, text_length int, signals jsonb, rules_act text, clf_act text,
  status text, acts text[], day text, slot text, why text,
  ai_used text NOT NULL DEFAULT 'no', action_taken text, stratum text, sample_prob real,
  label_act text, label_day text, label_slot text, label_by text, label_at timestamptz,
  label_blind smallint, reader_right smallint);
CREATE INDEX IF NOT EXISTS message_reading_time ON message_reading (created_at);
CREATE INDEX IF NOT EXISTS message_reading_conversation ON message_reading (conversation_id);
