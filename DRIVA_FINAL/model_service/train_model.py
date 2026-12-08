"""
train_model.py (v2) - trains the FINAL model (Logistic Regression L2) for checkpoints A, B and C
and saves them in ONE file: model_bundle.joblib

v2 uses the old 19 features PLUS age, gender, special needs, international flag and the parents'
occupation group (9 broad groups each).  Regularisation strength C is re-tuned on the training rows
(3-fold inner CV, scoring macro-F1) because the feature set changed.

Run once on your laptop:   python train_model.py --data data.csv --split split_indices.json
Trains on the 3539 TRAINING rows only (the locked 885-row test set is never used).
The Dropout threshold (for 80% recall) is chosen from out-of-fold predictions on training rows.
"""
# ==================================================================================================
# MODEL TRAINING - run once on a laptop. NOT used by the live website.
# Output: model_bundle.joblib (three models: checkpoints A, B, C).
# Key facts for judges:
#  - Model: Logistic Regression with L2 regularisation, class_weight='balanced'.
#  - Pipeline per checkpoint: fill gaps with the mean -> scale to the same range -> logistic regression.
#  - Trained only on the 3,539 TRAINING rows. The 885-row test set is locked and was never touched.
#  - The penalty strength C is chosen by 3-fold cross-validation scored on macro-F1.
#  - The dropout threshold is picked from out-of-fold predictions so that recall is about 80%.
# ==================================================================================================
import argparse, hashlib, json, sys, warnings
import joblib, numpy as np, pandas as pd
from sklearn.impute import SimpleImputer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import f1_score, precision_recall_curve
from sklearn.model_selection import GridSearchCV, StratifiedKFold, cross_val_predict
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler
import features as F

warnings.filterwarnings("ignore")
# SEED fixes the randomness so results are repeatable. FP is the fingerprint of the team's agreed train/test split.
SEED, FP = 42, "598f3aadcc7f5293ce4bb2b883582dcf"
# Class order: 0 = Dropout, 1 = Enrolled, 2 = Graduate.
LABELS = ["Dropout", "Enrolled", "Graduate"]
# Which columns each checkpoint model uses.
CP = {"A": F.NEW_A, "B": F.NEW_B, "C": F.NEW_C}
# Candidate regularisation strengths to try. In scikit-learn a SMALLER C means a STRONGER penalty (L2 shrinks weights more).
C_GRID = [0.01, 0.03, 0.1, 0.3, 1, 3, 10, 63.5]


# Read the UCI CSV. The file uses semicolons and sometimes has odd quotes/BOM characters, so this tidies the header names.
def load(path):
    first = open(path, encoding="utf-8-sig").readline().strip()
    if first.startswith('"') and first.endswith('"') and ";" in first:
        names = [c.strip().strip('"').replace("\t", "") for c in first[1:-1].replace('""', '"').split(";")]
        df = pd.read_csv(path, sep=";", skiprows=1, header=None, names=names, encoding="utf-8-sig")
    else:
        df = pd.read_csv(path, sep=";" if first.count(";") > first.count(",") else ",", encoding="utf-8-sig")
    df.columns = [c.strip().replace("﻿", "") for c in df.columns]
    return df


# The model recipe (a scikit-learn Pipeline, so the same steps run in training and in prediction):
# 1) SimpleImputer(mean)  - fills missing values with the training average
# 2) StandardScaler       - puts all columns on the same scale (needed for fair weights AND for the reason calculation)
# 3) LogisticRegression   - default penalty is L2; class_weight='balanced' stops the big Graduate class from drowning the Dropout class.
def make_pipe(C=1.0):
    # mean imputation: for 0/1 columns the mean is the training share, so a missing value is not
    # silently treated as "female" or "no special needs".  (Training rows have no gaps.)
    return Pipeline([("imputer", SimpleImputer(strategy="mean")), ("scaler", StandardScaler()),
                     ("model", LogisticRegression(C=C, class_weight="balanced", max_iter=5000,
                                                  random_state=SEED))])


# Training steps, in order.
def main():
    # Command-line options so you can run: python train_model.py --data data.csv --split split_indices.json
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", default="data.csv")
    ap.add_argument("--split", default="split_indices.json")
    a = ap.parse_args()
    df = load(a.data)
    # Sanity check: the dataset must have exactly 4,424 students.
    assert len(df) == 4424, f"expected 4424 rows, got {len(df)}"
    # Convert the outcome text (Dropout/Enrolled/Graduate) to numbers 0/1/2.
    y_all = df["Target"].map({n: i for i, n in enumerate(LABELS)}).to_numpy()
    X_all = F.build_features(df)
    s = json.load(open(a.split))
    tr = np.array(s.get("train_idx", s.get("train")), dtype="int64")
    # Check the training rows are exactly the team's agreed split (so nobody trains on the test rows by accident).
    fp = hashlib.md5(tr.tobytes()).hexdigest()
    print("split fingerprint:", fp)
    if fp != FP:
        sys.exit("Split fingerprint mismatch - use the team's split_indices.json")
    # Keep ONLY the training rows. Test rows are never used here.
    X, y = X_all.iloc[tr].reset_index(drop=True), y_all[tr]
    bundle = {"labels": LABELS, "version": "v2", "models": {}}
    # Repeat the same steps for checkpoint A, B and C.
    for cp, cols in CP.items():
        # Try each C in C_GRID with 3-fold cross-validation and keep the one with the best macro-F1 (macro-F1 treats all three classes equally).
        search = GridSearchCV(make_pipe(), {"model__C": C_GRID}, scoring="f1_macro",
                              cv=StratifiedKFold(3, shuffle=True, random_state=SEED)).fit(X[cols], y)
        bestC = search.best_params_["model__C"]
        pipe = make_pipe(bestC)
        # Out-of-fold predictions: each student is predicted by a model that did NOT see them, giving honest probabilities.
        oof = cross_val_predict(pipe, X[cols], y, cv=StratifiedKFold(5, shuffle=True, random_state=SEED),
                                method="predict_proba")
        # Find the highest probability cut-off that still catches at least 80% of real dropouts (recall >= 0.80).
        _, rec, thr = precision_recall_curve((y == 0).astype(int), oof[:, 0])
        ok = np.where(rec[:-1] >= 0.80)[0]
        t = float(thr[ok[-1]]) if len(ok) else float(thr[0])
        # Final fit on ALL training rows with the chosen C.
        pipe.fit(X[cols], y)
        # Save this checkpoint's model, its columns, its threshold, its C and its cross-validated macro-F1.
        bundle["models"][cp] = {"pipeline": pipe, "columns": cols, "threshold": round(t, 4), "C": bestC,
                                "train_macro_f1_oof": round(float(f1_score(y, oof.argmax(1), average="macro")), 4)}
        print(f"checkpoint {cp}: {len(cols)} features | C={bestC} | out-of-fold macro-F1 "
              f"{bundle['models'][cp]['train_macro_f1_oof']} | Dropout threshold for 80% recall {t:.3f}")
    # Write everything to one file, which model_service/engine.py loads at start-up.
    joblib.dump(bundle, "model_bundle.joblib")
    print("Saved model_bundle.joblib")


if __name__ == "__main__":
    main()
