from datetime import datetime


RESERVATIONS = {

    "Jordan Taylor": {

        "bookingReference":
            "TH12345",

        "flightNumber":
            "AI101",

        "departure":
            "Bangalore",

        "arrival":
            "Singapore",

        "status":
            "Confirmed",

        "travelDate":
            "2026-11-10"
    }
}


def get_reservation_details(
    passenger_name: str
):

    reservation = RESERVATIONS.get(
        passenger_name
    )

    if not reservation:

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
            reservation
    }