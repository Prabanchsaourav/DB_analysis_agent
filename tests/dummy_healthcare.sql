-- ==========================================================================
-- DUMMY HEALTHCARE MANAGEMENT SYSTEM
-- A test schema with intentionally planted design issues for the DB Analysis
-- Agent to detect. This is NOT a real schema — every flaw is deliberate.
--
-- NOTE: All FKs are inline because the DDL parser only handles CREATE TABLE
-- and CREATE INDEX statements (not ALTER TABLE).
-- ==========================================================================

-- --------------------------------------------------------------------------
-- specialties: lookup table for medical specialties
-- --------------------------------------------------------------------------
CREATE TABLE specialties (
    id   SERIAL PRIMARY KEY,
    name VARCHAR(100) NOT NULL
);

-- --------------------------------------------------------------------------
-- staff: general hospital staff
-- Planted: password column (PLAINTEXT SECRET)
-- Planted: FK cycle — staff.department_id -> departments, departments.head_staff_id -> staff
-- (the departments side references staff, and staff references departments)
-- --------------------------------------------------------------------------
CREATE TABLE staff (
    id            SERIAL PRIMARY KEY,
    first_name    VARCHAR(80) NOT NULL,
    last_name     VARCHAR(80) NOT NULL,
    email         VARCHAR(150) NOT NULL,
    password      VARCHAR(100) NOT NULL,
    role          VARCHAR(40),
    department_id INTEGER,
    hired_at      TIMESTAMP DEFAULT NOW()
);

-- --------------------------------------------------------------------------
-- departments: hospital departments
-- Planted: FK cycle with staff (head_staff_id -> staff.id)
-- Planted: staff.department_id references this table (added inline below)
-- --------------------------------------------------------------------------
CREATE TABLE departments (
    id            SERIAL PRIMARY KEY,
    name          VARCHAR(100) NOT NULL,
    floor_number  INTEGER,
    head_staff_id INTEGER REFERENCES staff(id)
);

-- --------------------------------------------------------------------------
-- doctors: doctor profiles
-- Planted PII: phone, email
-- --------------------------------------------------------------------------
CREATE TABLE doctors (
    id         SERIAL PRIMARY KEY,
    first_name VARCHAR(80) NOT NULL,
    last_name  VARCHAR(80) NOT NULL,
    email      VARCHAR(150) NOT NULL,
    phone      VARCHAR(20),
    license_no VARCHAR(40) NOT NULL,
    created_at TIMESTAMP DEFAULT NOW()
);

-- --------------------------------------------------------------------------
-- doctor_specialties: JUNCTION TABLE (M-N between doctors and specialties)
-- Planted: junction / M-N detection
-- --------------------------------------------------------------------------
CREATE TABLE doctor_specialties (
    doctor_id    INTEGER NOT NULL REFERENCES doctors(id),
    specialty_id INTEGER NOT NULL REFERENCES specialties(id),
    PRIMARY KEY (doctor_id, specialty_id)
);

-- --------------------------------------------------------------------------
-- patients: patient records
-- Planted PII: ssn, email, phone, date_of_birth, gender, address
-- --------------------------------------------------------------------------
CREATE TABLE patients (
    id             SERIAL PRIMARY KEY,
    first_name     VARCHAR(80) NOT NULL,
    last_name      VARCHAR(80) NOT NULL,
    ssn            VARCHAR(11),
    email          VARCHAR(150),
    phone          VARCHAR(20),
    date_of_birth  DATE NOT NULL,
    gender         VARCHAR(10),
    address        TEXT,
    created_at     TIMESTAMP DEFAULT NOW(),
    updated_at     TIMESTAMP DEFAULT NOW()
);

-- --------------------------------------------------------------------------
-- appointments: doctor-patient visits
-- Planted: duplicate index on (patient_id)
-- --------------------------------------------------------------------------
CREATE TABLE appointments (
    id           SERIAL PRIMARY KEY,
    patient_id   INTEGER NOT NULL REFERENCES patients(id),
    doctor_id    INTEGER NOT NULL REFERENCES doctors(id),
    scheduled_at TIMESTAMP NOT NULL,
    status       VARCHAR(20) DEFAULT 'scheduled',
    notes        TEXT,
    created_at   TIMESTAMP DEFAULT NOW()
);
CREATE INDEX idx_appt_patient     ON appointments(patient_id);
CREATE INDEX idx_appt_patient_dup ON appointments(patient_id);
CREATE INDEX idx_appt_doctor      ON appointments(doctor_id);

-- --------------------------------------------------------------------------
-- medical_records: diagnosis history
-- Planted PII: diagnosis (health category)
-- Planted: FK without index on appointment_id and patient_id
-- --------------------------------------------------------------------------
CREATE TABLE medical_records (
    id              SERIAL PRIMARY KEY,
    patient_id      INTEGER NOT NULL REFERENCES patients(id),
    appointment_id  INTEGER NOT NULL REFERENCES appointments(id),
    diagnosis       TEXT NOT NULL,
    treatment       TEXT,
    recorded_at     TIMESTAMP DEFAULT NOW()
);

-- --------------------------------------------------------------------------
-- prescriptions: drug prescriptions
-- Planted: nullable FK to medical_records (deliberate optional link)
-- --------------------------------------------------------------------------
CREATE TABLE prescriptions (
    id                SERIAL PRIMARY KEY,
    medical_record_id INTEGER REFERENCES medical_records(id),
    drug_name         VARCHAR(200) NOT NULL,
    dosage            VARCHAR(100) NOT NULL,
    duration_days     INTEGER,
    prescribed_at     TIMESTAMP DEFAULT NOW()
);

-- --------------------------------------------------------------------------
-- billing: invoice records
-- Planted: NO PRIMARY KEY
-- Planted PII: card_number (financial), account_number (financial)
-- Planted: no created_at / updated_at timestamps
-- --------------------------------------------------------------------------
CREATE TABLE billing (
    invoice_number  VARCHAR(30) NOT NULL,
    patient_id      INTEGER NOT NULL REFERENCES patients(id),
    appointment_id  INTEGER NOT NULL REFERENCES appointments(id),
    amount          NUMERIC(10, 2) NOT NULL,
    card_number     VARCHAR(20),
    account_number  VARCHAR(30),
    payment_status  VARCHAR(20) DEFAULT 'pending'
);

-- --------------------------------------------------------------------------
-- insurance_claims: claims processing
-- Planted: IMPLIED FK — patient_id has NO REFERENCES constraint but
--          the name pattern should trigger implied-fk detection
-- Planted: no created_at / updated_at timestamps
-- --------------------------------------------------------------------------
CREATE TABLE insurance_claims (
    id              SERIAL PRIMARY KEY,
    patient_id      INTEGER NOT NULL,
    claim_number    VARCHAR(40) NOT NULL,
    amount_claimed  NUMERIC(10, 2) NOT NULL,
    amount_approved NUMERIC(10, 2),
    status          VARCHAR(20) DEFAULT 'submitted'
);

-- --------------------------------------------------------------------------
-- lab_results: laboratory test results
-- Planted PII: blood_group (health category)
-- --------------------------------------------------------------------------
CREATE TABLE lab_results (
    id              SERIAL PRIMARY KEY,
    patient_id      INTEGER NOT NULL REFERENCES patients(id),
    appointment_id  INTEGER REFERENCES appointments(id),
    test_name       VARCHAR(150) NOT NULL,
    result_value    VARCHAR(200),
    blood_group     VARCHAR(5),
    tested_at       TIMESTAMP DEFAULT NOW()
);

-- --------------------------------------------------------------------------
-- audit_logs: system event logs
-- Planted: ORPHAN TABLE (no FKs in or out — completely standalone)
-- Planted PII: ip_address (contact category)
-- --------------------------------------------------------------------------
CREATE TABLE audit_logs (
    id          SERIAL PRIMARY KEY,
    event_type  VARCHAR(60) NOT NULL,
    payload     TEXT,
    ip_address  VARCHAR(45),
    created_at  TIMESTAMP DEFAULT NOW()
);
