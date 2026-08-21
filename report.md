# Database Analysis Report

- **Source**: ddl (postgres)
- **Schemas**: 
- **Extracted**: 2026-08-21T15:23:18.853208
- **Report generated**: 2026-08-21T15:23:22
- **Tables**: 13 · **Views**: 0

> This analysis reads database metadata only. No table rows were read; row counts come from the database's own catalog estimates unless marked *exact*.
>
> Column names classified as personal or sensitive data are masked as `redacted_<category>_<n>`. The unmasked schema is in `output/schema.json`.

## Summary

| Severity | Findings |
| --- | --- |
| HIGH | 14 |
| MEDIUM | 26 |
| LOW | 4 |
| INFO | 15 |
| **Total** | **59** |

- Tables: **13**
- Declared relationships: **12**
- Relationships implied by naming but not enforced: **2**
- Junction (many-to-many) tables: **1**
- Tables with no relationships: **2**
- Foreign key cycles: **0**
- Columns classified as personal/sensitive: **22**

## Findings

### HIGH (14)

**`fk-type-mismatch` — appointments**

appointments.patient_id is INT but references patients.id which is SERIAL.

*Why it matters:* Mismatched key types force an implicit cast on every join, which can stop the index being used, and the narrower side will overflow first - the child column runs out of range while the parent keeps growing.

*Suggested fix:* Widen appointments.patient_id to SERIAL so both sides of the relationship are the same type.

**`fk-type-mismatch` — appointments**

appointments.doctor_id is INT but references doctors.id which is SERIAL.

*Why it matters:* Mismatched key types force an implicit cast on every join, which can stop the index being used, and the narrower side will overflow first - the child column runs out of range while the parent keeps growing.

*Suggested fix:* Widen appointments.doctor_id to SERIAL so both sides of the relationship are the same type.

**`fk-type-mismatch` — billing**

billing.patient_id is INT but references patients.id which is SERIAL.

*Why it matters:* Mismatched key types force an implicit cast on every join, which can stop the index being used, and the narrower side will overflow first - the child column runs out of range while the parent keeps growing.

*Suggested fix:* Widen billing.patient_id to SERIAL so both sides of the relationship are the same type.

**`fk-type-mismatch` — billing**

billing.appointment_id is INT but references appointments.id which is SERIAL.

*Why it matters:* Mismatched key types force an implicit cast on every join, which can stop the index being used, and the narrower side will overflow first - the child column runs out of range while the parent keeps growing.

*Suggested fix:* Widen billing.appointment_id to SERIAL so both sides of the relationship are the same type.

**`fk-type-mismatch` — departments**

departments.head_staff_id is INT but references staff.id which is SERIAL.

*Why it matters:* Mismatched key types force an implicit cast on every join, which can stop the index being used, and the narrower side will overflow first - the child column runs out of range while the parent keeps growing.

*Suggested fix:* Widen departments.head_staff_id to SERIAL so both sides of the relationship are the same type.

**`fk-type-mismatch` — doctor_specialties**

doctor_specialties.doctor_id is INT but references doctors.id which is SERIAL.

*Why it matters:* Mismatched key types force an implicit cast on every join, which can stop the index being used, and the narrower side will overflow first - the child column runs out of range while the parent keeps growing.

*Suggested fix:* Widen doctor_specialties.doctor_id to SERIAL so both sides of the relationship are the same type.

**`fk-type-mismatch` — doctor_specialties**

doctor_specialties.specialty_id is INT but references specialties.id which is SERIAL.

*Why it matters:* Mismatched key types force an implicit cast on every join, which can stop the index being used, and the narrower side will overflow first - the child column runs out of range while the parent keeps growing.

*Suggested fix:* Widen doctor_specialties.specialty_id to SERIAL so both sides of the relationship are the same type.

**`fk-type-mismatch` — lab_results**

lab_results.patient_id is INT but references patients.id which is SERIAL.

*Why it matters:* Mismatched key types force an implicit cast on every join, which can stop the index being used, and the narrower side will overflow first - the child column runs out of range while the parent keeps growing.

*Suggested fix:* Widen lab_results.patient_id to SERIAL so both sides of the relationship are the same type.

**`fk-type-mismatch` — lab_results**

lab_results.appointment_id is INT but references appointments.id which is SERIAL.

*Why it matters:* Mismatched key types force an implicit cast on every join, which can stop the index being used, and the narrower side will overflow first - the child column runs out of range while the parent keeps growing.

*Suggested fix:* Widen lab_results.appointment_id to SERIAL so both sides of the relationship are the same type.

**`fk-type-mismatch` — medical_records**

medical_records.patient_id is INT but references patients.id which is SERIAL.

*Why it matters:* Mismatched key types force an implicit cast on every join, which can stop the index being used, and the narrower side will overflow first - the child column runs out of range while the parent keeps growing.

*Suggested fix:* Widen medical_records.patient_id to SERIAL so both sides of the relationship are the same type.

**`fk-type-mismatch` — medical_records**

medical_records.appointment_id is INT but references appointments.id which is SERIAL.

*Why it matters:* Mismatched key types force an implicit cast on every join, which can stop the index being used, and the narrower side will overflow first - the child column runs out of range while the parent keeps growing.

*Suggested fix:* Widen medical_records.appointment_id to SERIAL so both sides of the relationship are the same type.

**`fk-type-mismatch` — prescriptions**

prescriptions.redacted_health_1 is INT but references medical_records.id which is SERIAL.

*Why it matters:* Mismatched key types force an implicit cast on every join, which can stop the index being used, and the narrower side will overflow first - the child column runs out of range while the parent keeps growing.

*Suggested fix:* Widen prescriptions.redacted_health_1 to SERIAL so both sides of the relationship are the same type.

**`no-primary-key` — billing**

Table 'billing' has no primary key.

*Why it matters:* Without a primary key there is no reliable way to redacted_contact_1 a single row: updates and deletes can hit duplicates, most ORMs refuse to map the table, and logical replication cannot track changes.

*Suggested fix:* Add a primary key - either a natural key that is genuinely unique, or a surrogate identity column.

**`plaintext-secret` — staff**

staff.redacted_secret_1 looks like a credential stored in a readable column.

*Why it matters:* Anything readable in the database is readable to every backup, replica, dump and support query. Credentials should never be recoverable from storage.

*Suggested fix:* Store a strong one-way hash (name it *_hash), or keep the secret in a vault and reference it.

### MEDIUM (26)

**`fk-no-index` — billing**

Foreign key billing.patient_id -> patients has no supporting index.

*Why it matters:* Every join across this relationship scans the whole child table, and so does the parent side of any DELETE or UPDATE of the referenced key - the database must check the child table for references and has no index to do it with.

*Suggested fix:* CREATE INDEX ON billing (patient_id);

**`fk-no-index` — billing**

Foreign key billing.appointment_id -> appointments has no supporting index.

*Why it matters:* Every join across this relationship scans the whole child table, and so does the parent side of any DELETE or UPDATE of the referenced key - the database must check the child table for references and has no index to do it with.

*Suggested fix:* CREATE INDEX ON billing (appointment_id);

**`fk-no-index` — departments**

Foreign key departments.head_staff_id -> staff has no supporting index.

*Why it matters:* Every join across this relationship scans the whole child table, and so does the parent side of any DELETE or UPDATE of the referenced key - the database must check the child table for references and has no index to do it with.

*Suggested fix:* CREATE INDEX ON departments (head_staff_id);

**`fk-no-index` — doctor_specialties**

Foreign key doctor_specialties.specialty_id -> specialties has no supporting index.

*Why it matters:* Every join across this relationship scans the whole child table, and so does the parent side of any DELETE or UPDATE of the referenced key - the database must check the child table for references and has no index to do it with.

*Suggested fix:* CREATE INDEX ON doctor_specialties (specialty_id);

**`fk-no-index` — lab_results**

Foreign key lab_results.patient_id -> patients has no supporting index.

*Why it matters:* Every join across this relationship scans the whole child table, and so does the parent side of any DELETE or UPDATE of the referenced key - the database must check the child table for references and has no index to do it with.

*Suggested fix:* CREATE INDEX ON lab_results (patient_id);

**`fk-no-index` — lab_results**

Foreign key lab_results.appointment_id -> appointments has no supporting index.

*Why it matters:* Every join across this relationship scans the whole child table, and so does the parent side of any DELETE or UPDATE of the referenced key - the database must check the child table for references and has no index to do it with.

*Suggested fix:* CREATE INDEX ON lab_results (appointment_id);

**`fk-no-index` — medical_records**

Foreign key medical_records.patient_id -> patients has no supporting index.

*Why it matters:* Every join across this relationship scans the whole child table, and so does the parent side of any DELETE or UPDATE of the referenced key - the database must check the child table for references and has no index to do it with.

*Suggested fix:* CREATE INDEX ON medical_records (patient_id);

**`fk-no-index` — medical_records**

Foreign key medical_records.appointment_id -> appointments has no supporting index.

*Why it matters:* Every join across this relationship scans the whole child table, and so does the parent side of any DELETE or UPDATE of the referenced key - the database must check the child table for references and has no index to do it with.

*Suggested fix:* CREATE INDEX ON medical_records (appointment_id);

**`fk-no-index` — prescriptions**

Foreign key prescriptions.redacted_health_1 -> medical_records has no supporting index.

*Why it matters:* Every join across this relationship scans the whole child table, and so does the parent side of any DELETE or UPDATE of the referenced key - the database must check the child table for references and has no index to do it with.

*Suggested fix:* CREATE INDEX ON prescriptions (redacted_health_1);

**`implied-fk` — insurance_claims**

insurance_claims.patient_id looks like a reference to patients.id, but no foreign key constraint exists (confidence: high).

*Why it matters:* The relationship is real in the application but invisible to the database, so nothing stops a row pointing at a parent that was deleted or never existed. Orphan rows accumulate silently.

*Suggested fix:* Check for existing orphans, then add: ALTER TABLE insurance_claims ADD FOREIGN KEY (patient_id) REFERENCES patients(id);

**`implied-fk` — staff**

staff.department_id looks like a reference to departments.id, but no foreign key constraint exists (confidence: high).

*Why it matters:* The relationship is real in the application but invisible to the database, so nothing stops a row pointing at a parent that was deleted or never existed. Orphan rows accumulate silently.

*Suggested fix:* Check for existing orphans, then add: ALTER TABLE staff ADD FOREIGN KEY (department_id) REFERENCES departments(id);

**`pii-column` — audit_logs**

audit_logs.redacted_contact_1 looks like contact personal data (confidence: high).

*Why it matters:* Personal data carries obligations regardless of where it sits: a named owner, a retention period, restricted access, and a plan for deletion requests.

*Suggested fix:* Confirm the classification, restrict who can read the column, and record its retention rule.

**`pii-column` — billing**

billing.redacted_financial_1 looks like financial personal data (confidence: high).

*Why it matters:* Personal data carries obligations regardless of where it sits: a named owner, a retention period, restricted access, and a plan for deletion requests.

*Suggested fix:* Confirm the classification, restrict who can read the column, and record its retention rule.

**`pii-column` — billing**

billing.redacted_financial_2 looks like financial personal data (confidence: high).

*Why it matters:* Personal data carries obligations regardless of where it sits: a named owner, a retention period, restricted access, and a plan for deletion requests.

*Suggested fix:* Confirm the classification, restrict who can read the column, and record its retention rule.

**`pii-column` — doctors**

doctors.redacted_contact_1 looks like contact personal data (confidence: high).

*Why it matters:* Personal data carries obligations regardless of where it sits: a named owner, a retention period, restricted access, and a plan for deletion requests.

*Suggested fix:* Confirm the classification, restrict who can read the column, and record its retention rule.

**`pii-column` — doctors**

doctors.redacted_contact_2 looks like contact personal data (confidence: high).

*Why it matters:* Personal data carries obligations regardless of where it sits: a named owner, a retention period, restricted access, and a plan for deletion requests.

*Suggested fix:* Confirm the classification, restrict who can read the column, and record its retention rule.

**`pii-column` — lab_results**

lab_results.redacted_health_1 looks like health personal data (confidence: high).

*Why it matters:* Personal data carries obligations regardless of where it sits: a named owner, a retention period, restricted access, and a plan for deletion requests.

*Suggested fix:* Confirm the classification, restrict who can read the column, and record its retention rule.

**`pii-column` — medical_records**

medical_records.redacted_health_1 looks like health personal data (confidence: high).

*Why it matters:* Personal data carries obligations regardless of where it sits: a named owner, a retention period, restricted access, and a plan for deletion requests.

*Suggested fix:* Confirm the classification, restrict who can read the column, and record its retention rule.

**`pii-column` — patients**

patients.redacted_contact_1 looks like contact personal data (confidence: high).

*Why it matters:* Personal data carries obligations regardless of where it sits: a named owner, a retention period, restricted access, and a plan for deletion requests.

*Suggested fix:* Confirm the classification, restrict who can read the column, and record its retention rule.

**`pii-column` — patients**

patients.redacted_identity_1 looks like identity personal data (confidence: high).

*Why it matters:* Personal data carries obligations regardless of where it sits: a named owner, a retention period, restricted access, and a plan for deletion requests.

*Suggested fix:* Confirm the classification, restrict who can read the column, and record its retention rule.

**`pii-column` — patients**

patients.redacted_contact_1 looks like contact personal data (confidence: high).

*Why it matters:* Personal data carries obligations regardless of where it sits: a named owner, a retention period, restricted access, and a plan for deletion requests.

*Suggested fix:* Confirm the classification, restrict who can read the column, and record its retention rule.

**`pii-column` — patients**

patients.redacted_identity_2 looks like identity personal data (confidence: high).

*Why it matters:* Personal data carries obligations regardless of where it sits: a named owner, a retention period, restricted access, and a plan for deletion requests.

*Suggested fix:* Confirm the classification, restrict who can read the column, and record its retention rule.

**`pii-column` — patients**

patients.redacted_contact_2 looks like contact personal data (confidence: high).

*Why it matters:* Personal data carries obligations regardless of where it sits: a named owner, a retention period, restricted access, and a plan for deletion requests.

*Suggested fix:* Confirm the classification, restrict who can read the column, and record its retention rule.

**`pii-column` — patients**

patients.redacted_identity_3 looks like identity personal data (confidence: high).

*Why it matters:* Personal data carries obligations regardless of where it sits: a named owner, a retention period, restricted access, and a plan for deletion requests.

*Suggested fix:* Confirm the classification, restrict who can read the column, and record its retention rule.

**`pii-column` — prescriptions**

prescriptions.redacted_health_1 looks like health personal data (confidence: medium).

*Why it matters:* Personal data carries obligations regardless of where it sits: a named owner, a retention period, restricted access, and a plan for deletion requests.

*Suggested fix:* Confirm the classification, restrict who can read the column, and record its retention rule.

**`pii-column` — staff**

staff.redacted_contact_1 looks like contact personal data (confidence: high).

*Why it matters:* Personal data carries obligations regardless of where it sits: a named owner, a retention period, restricted access, and a plan for deletion requests.

*Suggested fix:* Confirm the classification, restrict who can read the column, and record its retention rule.

### LOW (4)

**`duplicate-index` — appointments**

Indexes 'idx_appt_patient' and 'idx_appt_patient_dup' on appointments cover the same columns (patient_id).

*Why it matters:* A redundant index costs disk, is maintained on every insert, update and delete, and gives the planner nothing the first index did not.

*Suggested fix:* DROP INDEX idx_appt_patient_dup;

**`nullable-fk` — departments**

departments.head_staff_id references staff but is nullable.

*Why it matters:* A nullable foreign key means the relationship is optional. That is often intended, but when it is not, NULL becomes a second meaning for 'missing' that every query has to handle.

*Suggested fix:* If the relationship is genuinely required, add NOT NULL. If it is optional, document what a NULL means here.

**`nullable-fk` — lab_results**

lab_results.appointment_id references appointments but is nullable.

*Why it matters:* A nullable foreign key means the relationship is optional. That is often intended, but when it is not, NULL becomes a second meaning for 'missing' that every query has to handle.

*Suggested fix:* If the relationship is genuinely required, add NOT NULL. If it is optional, document what a NULL means here.

**`nullable-fk` — prescriptions**

prescriptions.redacted_health_1 references medical_records but is nullable.

*Why it matters:* A nullable foreign key means the relationship is optional. That is often intended, but when it is not, NULL becomes a second meaning for 'missing' that every query has to handle.

*Suggested fix:* If the relationship is genuinely required, add NOT NULL. If it is optional, document what a NULL means here.

### INFO (15)

**`no-timestamps` — billing**

Table 'billing' has no created_at / updated_at column.

*Why it matters:* Without timestamps there is no way to tell when a row appeared or last changed, which makes incremental syncs, debugging and any audit question much harder.

*Suggested fix:* Add created_at and updated_at with database defaults.

**`no-timestamps` — departments**

Table 'departments' has no created_at / updated_at column.

*Why it matters:* Without timestamps there is no way to tell when a row appeared or last changed, which makes incremental syncs, debugging and any audit question much harder.

*Suggested fix:* Add created_at and updated_at with database defaults.

**`no-timestamps` — doctor_specialties**

Table 'doctor_specialties' has no created_at / updated_at column.

*Why it matters:* Without timestamps there is no way to tell when a row appeared or last changed, which makes incremental syncs, debugging and any audit question much harder.

*Suggested fix:* Add created_at and updated_at with database defaults.

**`no-timestamps` — insurance_claims**

Table 'insurance_claims' has no created_at / updated_at column.

*Why it matters:* Without timestamps there is no way to tell when a row appeared or last changed, which makes incremental syncs, debugging and any audit question much harder.

*Suggested fix:* Add created_at and updated_at with database defaults.

**`no-timestamps` — lab_results**

Table 'lab_results' has no created_at / updated_at column.

*Why it matters:* Without timestamps there is no way to tell when a row appeared or last changed, which makes incremental syncs, debugging and any audit question much harder.

*Suggested fix:* Add created_at and updated_at with database defaults.

**`no-timestamps` — medical_records**

Table 'medical_records' has no created_at / updated_at column.

*Why it matters:* Without timestamps there is no way to tell when a row appeared or last changed, which makes incremental syncs, debugging and any audit question much harder.

*Suggested fix:* Add created_at and updated_at with database defaults.

**`no-timestamps` — prescriptions**

Table 'prescriptions' has no created_at / updated_at column.

*Why it matters:* Without timestamps there is no way to tell when a row appeared or last changed, which makes incremental syncs, debugging and any audit question much harder.

*Suggested fix:* Add created_at and updated_at with database defaults.

**`no-timestamps` — specialties**

Table 'specialties' has no created_at / updated_at column.

*Why it matters:* Without timestamps there is no way to tell when a row appeared or last changed, which makes incremental syncs, debugging and any audit question much harder.

*Suggested fix:* Add created_at and updated_at with database defaults.

**`no-timestamps` — staff**

Table 'staff' has no created_at / updated_at column.

*Why it matters:* Without timestamps there is no way to tell when a row appeared or last changed, which makes incremental syncs, debugging and any audit question much harder.

*Suggested fix:* Add created_at and updated_at with database defaults.

**`orphan-table` — audit_logs**

Table 'audit_logs' has no declared relationships in or out.

*Why it matters:* Either it is genuinely standalone (settings, lookups, logs) or it is connected to the rest of the model only in application code, with nothing enforcing it.

*Suggested fix:* Confirm it is meant to stand alone; if it is not, add the missing foreign keys.

**`orphan-table` — insurance_claims**

Table 'insurance_claims' has no declared relationships in or out.

*Why it matters:* Either it is genuinely standalone (settings, lookups, logs) or it is connected to the rest of the model only in application code, with nothing enforcing it.

*Suggested fix:* Confirm it is meant to stand alone; if it is not, add the missing foreign keys.

**`unbounded-text` — appointments**

appointments stores notes as unbounded text.

*Why it matters:* Fine for genuine free text. When the value actually has a known maximum, an unbounded type moves validation entirely into application code, where it is easy to forget.

*Suggested fix:* Use a bounded type or a CHECK constraint where a maximum length exists.

**`unbounded-text` — audit_logs**

audit_logs stores payload as unbounded text.

*Why it matters:* Fine for genuine free text. When the value actually has a known maximum, an unbounded type moves validation entirely into application code, where it is easy to forget.

*Suggested fix:* Use a bounded type or a CHECK constraint where a maximum length exists.

**`unbounded-text` — medical_records**

medical_records stores redacted_health_1, treatment as unbounded text.

*Why it matters:* Fine for genuine free text. When the value actually has a known maximum, an unbounded type moves validation entirely into application code, where it is easy to forget.

*Suggested fix:* Use a bounded type or a CHECK constraint where a maximum length exists.

**`unbounded-text` — patients**

patients stores redacted_contact_1 as unbounded text.

*Why it matters:* Fine for genuine free text. When the value actually has a known maximum, an unbounded type moves validation entirely into application code, where it is easy to forget.

*Suggested fix:* Use a bounded type or a CHECK constraint where a maximum length exists.

## Relationships

| From | Columns | To | Cardinality | Enforced |
| --- | --- | --- | --- | --- |
| departments | head_staff_id | staff | 1-N | yes |
| doctor_specialties | doctor_id | doctors | M-N | yes |
| doctor_specialties | specialty_id | specialties | M-N | yes |
| appointments | patient_id | patients | 1-N | yes |
| appointments | doctor_id | doctors | 1-N | yes |
| medical_records | patient_id | patients | 1-N | yes |
| medical_records | appointment_id | appointments | 1-N | yes |
| prescriptions | redacted_health_1 | medical_records | 1-N | yes |
| billing | patient_id | patients | 1-N | yes |
| billing | appointment_id | appointments | 1-N | yes |
| lab_results | patient_id | patients | 1-N | yes |
| lab_results | appointment_id | appointments | 1-N | yes |
| staff | department_id | departments | 1-N | **no** (high confidence) |
| insurance_claims | patient_id | patients | 1-N | **no** (high confidence) |

**Junction tables (many-to-many):** doctor_specialties

**Tables with no relationships:** audit_logs, insurance_claims

**Most connected tables:**

- `appointments` — referenced by 3, references 2
- `patients` — referenced by 4, references 0
- `medical_records` — referenced by 1, references 2
- `billing` — referenced by 0, references 2
- `doctor_specialties` — referenced by 0, references 2

## Entity relationship diagram

```mermaid
erDiagram
    appointments {
        serial id PK
        int patient_id FK
        int doctor_id FK
        timestamp scheduled_at
        varchar_20 status
        text notes
        timestamp created_at
    }
    audit_logs {
        serial id PK
        varchar_60 event_type
        text payload
        varchar_45 redacted_contact_1
        timestamp created_at
    }
    billing {
        varchar_30 invoice_number
        int patient_id FK
        int appointment_id FK
        decimal_10_2 amount
        varchar_20 redacted_financial_2
        varchar_30 redacted_financial_1
        varchar_20 payment_status
    }
    departments {
        serial id PK
        varchar_100 name
        int floor_number
        int head_staff_id FK
    }
    doctor_specialties {
        int doctor_id PK
        int specialty_id PK
    }
    doctors {
        serial id PK
        varchar_80 redacted_name_1
        varchar_80 redacted_name_2
        varchar_150 redacted_contact_1
        varchar_20 redacted_contact_2
        varchar_40 license_no
        timestamp created_at
    }
    insurance_claims {
        serial id PK
        int patient_id
        varchar_40 claim_number
        decimal_10_2 amount_claimed
        decimal_10_2 amount_approved
        varchar_20 status
    }
    lab_results {
        serial id PK
        int patient_id FK
        int appointment_id FK
        varchar_150 test_name
        varchar_200 result_value
        varchar_5 redacted_health_1
        timestamp tested_at
    }
    medical_records {
        serial id PK
        int patient_id FK
        int appointment_id FK
        text redacted_health_1
        text treatment
        timestamp recorded_at
    }
    patients {
        serial id PK
        varchar_80 redacted_name_1
        varchar_80 redacted_name_2
        varchar_11 redacted_identity_3
        varchar_150 redacted_contact_1
        varchar_20 redacted_contact_2
        date redacted_identity_1
        varchar_10 redacted_identity_2
        text redacted_contact_1
        timestamp created_at
        timestamp updated_at
    }
    prescriptions {
        serial id PK
        int redacted_health_1 FK
        varchar_200 drug_name
        varchar_100 dosage
        int duration_days
        timestamp prescribed_at
    }
    specialties {
        serial id PK
        varchar_100 name
    }
    staff {
        serial id PK
        varchar_80 redacted_name_1
        varchar_80 redacted_name_2
        varchar_150 redacted_contact_1
        varchar_100 redacted_secret_1
        varchar_40 role
        int department_id
        timestamp hired_at
    }
    staff ||--o{ departments : "head_staff_id"
    doctors ||--o{ doctor_specialties : "doctor_id"
    specialties ||--o{ doctor_specialties : "specialty_id"
    patients ||--o{ appointments : "patient_id"
    doctors ||--o{ appointments : "doctor_id"
    patients ||--o{ medical_records : "patient_id"
    appointments ||--o{ medical_records : "appointment_id"
    medical_records ||--o{ prescriptions : "redacted_health_1"
    patients ||--o{ billing : "patient_id"
    appointments ||--o{ billing : "appointment_id"
    patients ||--o{ lab_results : "patient_id"
    appointments ||--o{ lab_results : "appointment_id"
    departments ||..o{ staff : "department_id (implied)"
    patients ||..o{ insurance_claims : "patient_id (implied)"
```

## Data classification

22 column(s) across 8 table(s) look like personal or sensitive data. Classification is based on column names and types only - review it, do not trust it blindly.

| Table | Column | Category | Confidence | Protected |
| --- | --- | --- | --- | --- |
| audit_logs | redacted_contact_1 | contact | high | no |
| billing | redacted_financial_1 | financial | high | no |
| billing | redacted_financial_2 | financial | high | no |
| doctors | redacted_contact_1 | contact | high | no |
| doctors | redacted_name_1 | name | high | no |
| doctors | redacted_name_2 | name | high | no |
| doctors | redacted_contact_2 | contact | high | no |
| lab_results | redacted_health_1 | health | high | no |
| medical_records | redacted_health_1 | health | high | no |
| patients | redacted_contact_1 | contact | high | no |
| patients | redacted_identity_1 | identity | high | no |
| patients | redacted_contact_2 | contact | high | no |
| patients | redacted_name_1 | name | high | no |
| patients | redacted_identity_2 | identity | high | no |
| patients | redacted_name_2 | name | high | no |
| patients | redacted_contact_3 | contact | high | no |
| patients | redacted_identity_3 | identity | high | no |
| prescriptions | redacted_health_1 | health | medium | no |
| staff | redacted_contact_1 | contact | high | no |
| staff | redacted_name_1 | name | high | no |
| staff | redacted_name_2 | name | high | no |
| staff | redacted_secret_1 | secret | high | no |

## Tables

### `appointments`

Rows: unknown · Columns: 7 · Primary key: id

| Column | Type | Null | Default | Key |
| --- | --- | --- | --- | --- |
| id | SERIAL | no |  | PK |
| patient_id | INT | no |  | FK |
| doctor_id | INT | no |  | FK |
| scheduled_at | TIMESTAMP | no |  |  |
| status | VARCHAR(20) | yes | 'scheduled' |  |
| notes | TEXT | yes |  |  |
| created_at | TIMESTAMP | yes | CURRENT_TIMESTAMP |  |

- FK: (patient_id) -> patients(id)
- FK: (doctor_id) -> doctors(id)

- index `idx_appt_patient` on (patient_id)
- index `idx_appt_patient_dup` on (patient_id)
- index `idx_appt_doctor` on (doctor_id)

- Findings: duplicate-index, fk-type-mismatch, unbounded-text

### `audit_logs`

Rows: unknown · Columns: 5 · Primary key: id

| Column | Type | Null | Default | Key |
| --- | --- | --- | --- | --- |
| id | SERIAL | no |  | PK |
| event_type | VARCHAR(60) | no |  |  |
| payload | TEXT | yes |  |  |
| redacted_contact_1 | VARCHAR(45) | yes |  |  |
| created_at | TIMESTAMP | yes | CURRENT_TIMESTAMP |  |

- Findings: orphan-table, pii-column, unbounded-text

### `billing`

Rows: unknown · Columns: 7 · Primary key: **none**

| Column | Type | Null | Default | Key |
| --- | --- | --- | --- | --- |
| invoice_number | VARCHAR(30) | no |  |  |
| patient_id | INT | no |  | FK |
| appointment_id | INT | no |  | FK |
| amount | DECIMAL(10, 2) | no |  |  |
| redacted_financial_2 | VARCHAR(20) | yes |  |  |
| redacted_financial_1 | VARCHAR(30) | yes |  |  |
| payment_status | VARCHAR(20) | yes | 'pending' |  |

- FK: (patient_id) -> patients(id)
- FK: (appointment_id) -> appointments(id)

- Findings: fk-no-index, fk-type-mismatch, no-primary-key, no-timestamps, pii-column

### `departments`

Rows: unknown · Columns: 4 · Primary key: id

| Column | Type | Null | Default | Key |
| --- | --- | --- | --- | --- |
| id | SERIAL | no |  | PK |
| name | VARCHAR(100) | no |  |  |
| floor_number | INT | yes |  |  |
| head_staff_id | INT | yes |  | FK |

- FK: (head_staff_id) -> staff(id)

- Findings: fk-no-index, fk-type-mismatch, no-timestamps, nullable-fk

### `doctor_specialties`

Rows: unknown · Columns: 2 · Primary key: doctor_id, specialty_id

| Column | Type | Null | Default | Key |
| --- | --- | --- | --- | --- |
| doctor_id | INT | no |  | PK, FK |
| specialty_id | INT | no |  | PK, FK |

- FK: (doctor_id) -> doctors(id)
- FK: (specialty_id) -> specialties(id)

- Findings: fk-no-index, fk-type-mismatch, no-timestamps

### `doctors`

Rows: unknown · Columns: 7 · Primary key: id

| Column | Type | Null | Default | Key |
| --- | --- | --- | --- | --- |
| id | SERIAL | no |  | PK |
| redacted_name_1 | VARCHAR(80) | no |  |  |
| redacted_name_2 | VARCHAR(80) | no |  |  |
| redacted_contact_1 | VARCHAR(150) | no |  |  |
| redacted_contact_2 | VARCHAR(20) | yes |  |  |
| license_no | VARCHAR(40) | no |  |  |
| created_at | TIMESTAMP | yes | CURRENT_TIMESTAMP |  |

- Findings: pii-column

### `insurance_claims`

Rows: unknown · Columns: 6 · Primary key: id

| Column | Type | Null | Default | Key |
| --- | --- | --- | --- | --- |
| id | SERIAL | no |  | PK |
| patient_id | INT | no |  |  |
| claim_number | VARCHAR(40) | no |  |  |
| amount_claimed | DECIMAL(10, 2) | no |  |  |
| amount_approved | DECIMAL(10, 2) | yes |  |  |
| status | VARCHAR(20) | yes | 'submitted' |  |

- Findings: implied-fk, no-timestamps, orphan-table

### `lab_results`

Rows: unknown · Columns: 7 · Primary key: id

| Column | Type | Null | Default | Key |
| --- | --- | --- | --- | --- |
| id | SERIAL | no |  | PK |
| patient_id | INT | no |  | FK |
| appointment_id | INT | yes |  | FK |
| test_name | VARCHAR(150) | no |  |  |
| result_value | VARCHAR(200) | yes |  |  |
| redacted_health_1 | VARCHAR(5) | yes |  |  |
| tested_at | TIMESTAMP | yes | CURRENT_TIMESTAMP |  |

- FK: (patient_id) -> patients(id)
- FK: (appointment_id) -> appointments(id)

- Findings: fk-no-index, fk-type-mismatch, no-timestamps, nullable-fk, pii-column

### `medical_records`

Rows: unknown · Columns: 6 · Primary key: id

| Column | Type | Null | Default | Key |
| --- | --- | --- | --- | --- |
| id | SERIAL | no |  | PK |
| patient_id | INT | no |  | FK |
| appointment_id | INT | no |  | FK |
| redacted_health_1 | TEXT | no |  |  |
| treatment | TEXT | yes |  |  |
| recorded_at | TIMESTAMP | yes | CURRENT_TIMESTAMP |  |

- FK: (patient_id) -> patients(id)
- FK: (appointment_id) -> appointments(id)

- Findings: fk-no-index, fk-type-mismatch, no-timestamps, pii-column, unbounded-text

### `patients`

Rows: unknown · Columns: 11 · Primary key: id

| Column | Type | Null | Default | Key |
| --- | --- | --- | --- | --- |
| id | SERIAL | no |  | PK |
| redacted_name_1 | VARCHAR(80) | no |  |  |
| redacted_name_2 | VARCHAR(80) | no |  |  |
| redacted_identity_3 | VARCHAR(11) | yes |  |  |
| redacted_contact_2 | VARCHAR(150) | yes |  |  |
| redacted_contact_3 | VARCHAR(20) | yes |  |  |
| redacted_identity_1 | DATE | no |  |  |
| redacted_identity_2 | VARCHAR(10) | yes |  |  |
| redacted_contact_1 | TEXT | yes |  |  |
| created_at | TIMESTAMP | yes | CURRENT_TIMESTAMP |  |
| updated_at | TIMESTAMP | yes | CURRENT_TIMESTAMP |  |

- Findings: pii-column, unbounded-text

### `prescriptions`

Rows: unknown · Columns: 6 · Primary key: id

| Column | Type | Null | Default | Key |
| --- | --- | --- | --- | --- |
| id | SERIAL | no |  | PK |
| redacted_health_1 | INT | yes |  | FK |
| drug_name | VARCHAR(200) | no |  |  |
| dosage | VARCHAR(100) | no |  |  |
| duration_days | INT | yes |  |  |
| prescribed_at | TIMESTAMP | yes | CURRENT_TIMESTAMP |  |

- FK: (medical_record_id) -> medical_records(id)

- Findings: fk-no-index, fk-type-mismatch, no-timestamps, nullable-fk, pii-column

### `specialties`

Rows: unknown · Columns: 2 · Primary key: id

| Column | Type | Null | Default | Key |
| --- | --- | --- | --- | --- |
| id | SERIAL | no |  | PK |
| name | VARCHAR(100) | no |  |  |

- Findings: no-timestamps

### `staff`

Rows: unknown · Columns: 8 · Primary key: id

| Column | Type | Null | Default | Key |
| --- | --- | --- | --- | --- |
| id | SERIAL | no |  | PK |
| redacted_name_1 | VARCHAR(80) | no |  |  |
| redacted_name_2 | VARCHAR(80) | no |  |  |
| redacted_contact_1 | VARCHAR(150) | no |  |  |
| redacted_secret_1 | VARCHAR(100) | no |  |  |
| role | VARCHAR(40) | yes |  |  |
| department_id | INT | yes |  |  |
| hired_at | TIMESTAMP | yes | CURRENT_TIMESTAMP |  |

- Findings: implied-fk, no-timestamps, pii-column, plaintext-secret
