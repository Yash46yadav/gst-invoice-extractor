"""Create the private local bucket on first setup."""

from botocore.exceptions import ClientError

from backend.app.config import settings
from backend.app.services.storage import storage


def main() -> None:
    """Create the bucket if it does not exist."""
    client = storage()
    bucket = settings().s3_bucket
    try:
        client.head_bucket(Bucket=bucket)
    except ClientError as exc:
        if exc.response["ResponseMetadata"]["HTTPStatusCode"] != 404:
            raise
        client.create_bucket(Bucket=bucket)
    print("Private development bucket ready.")


if __name__ == "__main__":
    main()