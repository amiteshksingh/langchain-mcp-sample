from datetime import datetime


LOYALTY = {

    "Jordan Taylor": {

        "memberId":
            "LOY-9981",

        "tier":
            "Platinum",

        "points":
            185000,

        "benefits": [

            "Priority Boarding",

            "Lounge Access",

            "Seat Upgrade"
        ]
    }
}


def get_loyalty_profile(
    passenger_name: str
):

    profile = LOYALTY.get(
        passenger_name
    )

    if not profile:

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
            profile
    }