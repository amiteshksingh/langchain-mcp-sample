from datetime import datetime


REFUNDS = {

    "TH12345": {

        "eligible":
            True,

        "refundAmount":
            450,

        "currency":
            "USD",

        "policy":
            "Flexible Fare"
    }
}


def check_refund_eligibility(
    booking_reference: str
):

    refund = REFUNDS.get(
        booking_reference
    )

    if not refund:

        return {

            "status":
                "NOT_FOUND"
        }

    return {

        "status":
            "SUCCESS",

        "timestamp":
            datetime.utcnow().isoformat(),

        "data":
            refund
    }