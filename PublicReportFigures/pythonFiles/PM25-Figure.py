"""Reproduce the public report's PM2.5 prediction error chart."""

import argparse
from pathlib import Path
from urllib.request import urlopen

import matplotlib
import numpy as np
import pandas as pd
from sklearn.dummy import DummyRegressor
from sklearn.linear_model import LinearRegression
from sklearn.metrics import mean_absolute_percentage_error, mean_squared_error
from sklearn.model_selection import KFold, cross_val_predict

matplotlib.use("Agg")
from matplotlib import pyplot as plt
from matplotlib.lines import Line2D


ANALYSIS_DIR = Path(__file__).resolve().parent
INCOME_CSV = ANALYSIS_DIR.parent / "data" / "Chicago_Median_Income_By_Community_Area.csv"
AIR_EXPORT = "https://data.cityofchicago.org/api/v3/views/rtmx-vkjr/export.csv?accessType=DOWNLOAD"
OUTPUT_PATH = ANALYSIS_DIR / "Figures" / "PM25-Prediction-Error-Report.png"
PM25_COLUMN = "pm2_5ConcMass24HourMean.value"
FIRST_DAY = pd.Timestamp("2025-07-26", tz="UTC")
END_EXCLUSIVE = pd.Timestamp("2026-11-13", tz="UTC")
EXPECTED_ROWS = 126_435
COMMUNITY_COUNT = 77

# Held-out RMSE values saved in AndrewNarrativeAnalysis.ipynb.
ORIGINAL_BASELINE_RMSE = (0.67733773, 0.42954117, 0.86882780, 0.57386414, 0.53834817)
ORIGINAL_INCOME_RMSE = (0.70033589, 0.41548988, 0.85986228, 0.57669979, 0.53677859)


def load_community_data(air_data):
    air_columns = ["sensor_name", "startofperiod", PM25_COLUMN]
    if air_data is None:
        with urlopen(AIR_EXPORT, timeout=60) as response:
            air = pd.read_csv(response, usecols=air_columns)
    else:
        air = pd.read_csv(air_data, usecols=air_columns)

    dates = pd.to_datetime(air["startofperiod"], format="mixed", utc=True)
    air = air.loc[(dates >= FIRST_DAY) & (dates < END_EXCLUSIVE)].copy()
    if len(air) != EXPECTED_ROWS:
        raise ValueError(
            f"Found {len(air):,} air records in the original date range. "
            f"The notebook used {EXPECTED_ROWS:,}. Supply a matching export with --air-data."
        )

    income = pd.read_csv(INCOME_CSV, usecols=["Name", "INC_2020-2024"]).dropna(subset=["Name"])
    income["community_key"] = income["Name"].str.strip().str.casefold()
    income["median_income"] = pd.to_numeric(income["INC_2020-2024"], errors="coerce")

    air["community"] = air["sensor_name"].str.replace(r"\s+\d+$", "", regex=True).str.strip()
    air = air.loc[air["community"].str.casefold().isin(income["community_key"])].copy()
    air[PM25_COLUMN] = pd.to_numeric(air[PM25_COLUMN], errors="coerce")

    # Average daily readings for each sensor, then give each sensor equal weight in its area.
    sensors = air.groupby(["community", "sensor_name"])[PM25_COLUMN].mean()
    communities = sensors.groupby("community", sort=True).mean().rename("avg_pm25").reset_index()
    communities["community_key"] = communities["community"].str.casefold()
    model_data = communities.merge(
        income[["community_key", "median_income"]], on="community_key", how="left", validate="one_to_one",
    )
    values = model_data[["avg_pm25", "median_income"]]
    if len(values) != COMMUNITY_COUNT or not np.isfinite(values).all().all() or (values["avg_pm25"] <= 0).any():
        raise ValueError("Expected complete income data and positive PM2.5 levels for all 77 community areas.")
    return model_data


def calculate_percentage_errors(model_data):
    incomes = model_data[["median_income"]]
    measured = model_data["avg_pm25"].to_numpy()
    folds = list(KFold(n_splits=5, shuffle=True, random_state=42).split(incomes))
    predictions = []

    for name, model, original_rmse in (
        ("average baseline", DummyRegressor(strategy="mean"), ORIGINAL_BASELINE_RMSE),
        ("income regression", LinearRegression(), ORIGINAL_INCOME_RMSE),
    ):
        predicted = cross_val_predict(model, incomes, measured, cv=folds)
        fold_rmse = [np.sqrt(mean_squared_error(measured[test], predicted[test])) for _, test in folds]
        if not np.allclose(fold_rmse, original_rmse, atol=1e-8, rtol=0):
            raise ValueError(f"The {name} does not reproduce the notebook's test scores. Check the air-data export.")
        predictions.append(predicted)

    baseline_predictions, income_predictions = predictions
    fold_gaps = [
        100 * abs(
            mean_absolute_percentage_error(measured[test], baseline_predictions[test])
            - mean_absolute_percentage_error(measured[test], income_predictions[test])
        )
        for _, test in folds
    ]
    if max(fold_gaps) >= 0.3:
        raise ValueError("The test-group errors do not support the chart's caption.")

    # Pool held-out predictions so every community contributes equally.
    baseline_error = 100 * mean_absolute_percentage_error(measured, baseline_predictions)
    income_error = 100 * mean_absolute_percentage_error(measured, income_predictions)
    return baseline_error, income_error


def save_chart(baseline_error, income_error, output):
    ink, secondary, slate = "#27292B", "#4D555C", "#405C76"
    left, right, plot_left = 0.059, 0.941, 0.443

    with plt.rc_context({"font.family": "DejaVu Sans", "text.color": ink}):
        fig = plt.figure(figsize=(8.8, 4.4), dpi=150, facecolor="white")
        fig.text(
            left, 0.920, "Household income alone offered\nlittle help predicting air pollution",
            family="STIXGeneral", fontsize=29, linespacing=1.04, va="top",
        )
        fig.text(
            left, 0.695, "We compared two ways to predict fine particle pollution in 77 Chicago community areas.",
            fontsize=11.5, color=secondary, va="top",
        )
        fig.text(
            plot_left, 0.609, "Average percentage error (lower is better)",
            fontsize=10.9, color=secondary, va="bottom",
        )

        ax = fig.add_axes([plot_left, 0.303, right - plot_left, 0.585 - 0.303], frameon=False)
        ax.set(xlim=(0, 5.85), ylim=(-0.20, 1.24), yticks=[])
        ax.set_xticks([0], ["0%"])
        ax.tick_params(axis="x", length=0, pad=5, labelsize=9.5, colors=secondary)
        ax.axvline(0, color="#A4AFB8", linewidth=0.9, clip_on=False)

        for y, score, label in (
            (0.84, baseline_error, "Guess the average pollution level"),
            (0.22, income_error, "Use median household income"),
        ):
            ax.barh(y, score, height=0.34, color=slate, zorder=2)
            ax.annotate(
                f"{score:.3f}%", xy=(score, y), xytext=(8, 0), textcoords="offset points",
                va="center", fontsize=14, weight="semibold",
            )
            label_y = fig.transFigure.inverted().transform(ax.transData.transform((0, y)))[1]
            fig.text(left, label_y, label, fontsize=11.9, va="center")

        fig.add_artist(Line2D(
            [left, right], [0.214, 0.214], transform=fig.transFigure, color="#C8CED2", linewidth=0.65,
        ))
        fig.text(
            left, 0.174, "The two methods performed about the same in all five rounds of testing.",
            fontsize=11.2, va="top",
        )
        fig.text(
            left, 0.117, "Each prediction’s error is expressed as a percentage of the measured pollution level.",
            fontsize=9.5, color=secondary, va="top",
        )

        fig.savefig(output, dpi=300, facecolor="white", metadata={
            "Title": "Household income alone offered little help predicting air pollution",
            "Description": (
                "Two bars compare mean absolute percentage error for held-out PM2.5 predictions "
                "across 77 Chicago community areas. "
                f"Guessing the training average had {baseline_error:.3f}% error; "
                f"linear regression using median household income had {income_error:.3f}% error. "
                "The errors were within 0.3 percentage points in each of five test groups. "
                "Recomputed from Chicago Data Portal dataset rtmx-vkjr using the data dates and splits "
                "in AndrewNarrativeAnalysis.ipynb."
            ),
        })
        plt.close(fig)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--air-data", type=Path, help="Use a local full Chicago air-quality CSV instead of downloading it.",
    )
    parser.add_argument("--output", type=Path, default=OUTPUT_PATH, help="Path for the report PNG.")
    args = parser.parse_args()

    try:
        model_data = load_community_data(args.air_data)
        baseline_error, income_error = calculate_percentage_errors(model_data)
        save_chart(baseline_error, income_error, args.output)
    except (OSError, ValueError) as error:
        parser.exit(1, f"Could not generate the report chart. {error}\n")

    print(
        f"Average prediction error: {baseline_error:.3f}% for the baseline, {income_error:.3f}% for the income model."
    )
    print(f"Saved {args.output}")


if __name__ == "__main__":
    main()
