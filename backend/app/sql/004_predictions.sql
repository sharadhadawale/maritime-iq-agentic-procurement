-- P5 delivery-delay models. Runs once per client database. Safe to run again.
-- Each row is one decision: use this model, or (without a model) go back to the baseline.
-- The newest row counts. Only an administrator adds rows; see bootstrap.py.
IF OBJECT_ID('procurement.prediction_model') IS NULL
CREATE TABLE procurement.prediction_model (
    decision_id INT IDENTITY(1,1) NOT NULL CONSTRAINT pk_prediction_model PRIMARY KEY,
    model       NVARCHAR(MAX) NULL CONSTRAINT ck_prediction_model CHECK (ISJSON(model) = 1),
    reason      NVARCHAR(400) NOT NULL,
    decided_by  VARCHAR(100)  NOT NULL,
    decided_at  DATETIME2(3)  NOT NULL CONSTRAINT df_prediction_decided DEFAULT SYSUTCDATETIME()
);
GO
