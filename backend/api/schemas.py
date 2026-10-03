"""Request validation and response contracts."""

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator


YesNo = Literal["Yes", "No"]
InternetOption = Literal["Yes", "No", "No internet service"]


class CustomerInput(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        allow_inf_nan=False,
        strict=True,
    )

    customer_id: str | None = Field(
        default=None,
        min_length=1,
        max_length=64,
        pattern=r"^[A-Za-z0-9][A-Za-z0-9_-]*$",
    )

    gender: Literal["Female", "Male"]
    SeniorCitizen: int = Field(ge=0, le=1)
    Partner: YesNo
    Dependents: YesNo
    tenure: int = Field(ge=0)
    PhoneService: YesNo
    MultipleLines: Literal["Yes", "No", "No phone service"]
    InternetService: Literal["DSL", "Fiber optic", "No"]
    OnlineSecurity: InternetOption
    OnlineBackup: InternetOption
    DeviceProtection: InternetOption
    TechSupport: InternetOption
    StreamingTV: InternetOption
    StreamingMovies: InternetOption
    Contract: Literal["Month-to-month", "One year", "Two year"]
    PaperlessBilling: YesNo
    PaymentMethod: Literal[
        "Electronic check",
        "Mailed check",
        "Bank transfer (automatic)",
        "Credit card (automatic)",
    ]
    MonthlyCharges: float = Field(ge=0)
    TotalCharges: float | None = Field(default=None, ge=0)

    @model_validator(mode="after")
    def validate_services(self):
        if self.PhoneService == "No":
            if self.MultipleLines != "No phone service":
                raise ValueError(
                    "MultipleLines must be 'No phone service' "
                    "when PhoneService is 'No'."
                )
        elif self.MultipleLines == "No phone service":
            raise ValueError(
                "MultipleLines cannot be 'No phone service' "
                "when PhoneService is 'Yes'."
            )

        internet_fields = (
            "OnlineSecurity",
            "OnlineBackup",
            "DeviceProtection",
            "TechSupport",
            "StreamingTV",
            "StreamingMovies",
        )

        for field in internet_fields:
            value = getattr(self, field)
            if self.InternetService == "No":
                if value != "No internet service":
                    raise ValueError(
                        f"{field} must be 'No internet service' "
                        "when InternetService is 'No'."
                    )
            elif value == "No internet service":
                raise ValueError(
                    f"{field} cannot be 'No internet service' "
                    "when internet service is enabled."
                )

        return self


class PredictionResponse(BaseModel):
    customer_id: str | None = None
    prediction_id: UUID
    model_version: str
    created_at: datetime
    churn_probability: float = Field(ge=0, le=1)
    prediction: Literal[0, 1]
    risk_level: Literal["Low Risk", "Medium Risk", "High Risk"]


class PredictionPage(BaseModel):
    items: list[PredictionResponse]
    limit: int
    offset: int
    has_more: bool
