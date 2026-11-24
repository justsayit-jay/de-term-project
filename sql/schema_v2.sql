-- Legacy rows acquire session status on their next parse of the saved source.
ALTER TABLE informs.session
    ADD COLUMN IF NOT EXISTS status text CHECK (status IN ('unmarked','no_show','cancelled','other')),
    ADD COLUMN IF NOT EXISTS status_marker text;

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_constraint
               WHERE conrelid = 'informs.presentation'::regclass AND conname = 'presentation_kind_check') THEN
        ALTER TABLE informs.presentation
            DROP CONSTRAINT presentation_kind_check,
            ADD CONSTRAINT presentation_kind_v2_check
                CHECK (kind IN ('talk','poster','panel_role','keynote','discussant'));
    END IF;
END
$$;
