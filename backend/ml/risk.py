"""Risk categories shared by individual and batch predictions."""


def get_risk_level(probability: float) -> str:
    if probability < 0.35:
        return "Low Risk"
    if probability < 0.65:
        return "Medium Risk"
    return "High Risk"
