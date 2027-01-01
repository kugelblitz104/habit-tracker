from datetime import datetime

from pydantic import BaseModel, Field


class ConnectedAppRead(BaseModel):
    id: str
    app_name: str
    profile_ids: list[int]
    created_date: datetime


class ConnectedAppList(BaseModel):
    connected_apps: list[ConnectedAppRead] = []


class AppRequestRead(BaseModel):
    app_name: str
    # Where the browser goes after the answer. The app picks its own name, so
    # this is the part that shows who is asking.
    redirect_host: str
    expires_date: datetime


class AppRequestApproval(BaseModel):
    profile_ids: list[int] = Field(min_length=1)


class AppRequestAnswer(BaseModel):
    redirect_url: str
