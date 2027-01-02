import sqlalchemy as sa
from datetime import datetime
from uuid import uuid4
from app.db.base import Base


def now():
    return datetime.utcnow()


def uid():
    return str(uuid4())


class Record:
    id = sa.Column(sa.String(36), primary_key=True, default=uid)
    owner = sa.Column(sa.BigInteger, nullable=False, index=True)
    created = sa.Column(sa.DateTime, default=now, index=True)
    data = sa.Column(sa.JSON, nullable=False, default=dict)


class Dataset(Record, Base):
    __tablename__ = "eval_datasets"
    title = sa.Column(sa.String(120), nullable=False)
    revision = sa.Column(sa.Integer, default=1)
    active = sa.Column(sa.Boolean, default=True)


class Version(Record, Base):
    __tablename__ = "eval_versions"
    dataset = sa.Column(sa.ForeignKey("eval_datasets.id"), index=True)
    revision = sa.Column(sa.Integer)
    __table_args__ = (sa.UniqueConstraint("dataset", "revision"),)


class Experiment(Record, Base):
    __tablename__ = "eval_experiments"
    version = sa.Column(sa.ForeignKey("eval_versions.id"), index=True)
    status = sa.Column(sa.String(32), index=True, default="queued")
    key = sa.Column(sa.String(64), nullable=False)
    __table_args__ = (sa.UniqueConstraint("owner", "key"),)


class Trial(Record, Base):
    __tablename__ = "eval_trials"
    experiment = sa.Column(sa.ForeignKey("eval_experiments.id"), index=True)
    case_id = sa.Column(sa.String(64), index=True)
    attempt = sa.Column(sa.Integer)
    status = sa.Column(sa.String(32), default="queued", index=True)
    lease = sa.Column(sa.DateTime, index=True)
    token = sa.Column(sa.String(36))
    __table_args__ = (sa.UniqueConstraint("experiment", "case_id", "attempt"),)


class Review(Record, Base):
    __tablename__ = "eval_reviews"
    trial = sa.Column(sa.ForeignKey("eval_trials.id"), index=True)


class Feedback(Record, Base):
    __tablename__ = "eval_feedback"
    message = sa.Column(sa.BigInteger, nullable=False, unique=True)


class Resource(Record, Base):
    __tablename__ = "eval_resources"
    trial = sa.Column(sa.ForeignKey("eval_trials.id"), index=True)
    status = sa.Column(sa.String(32), index=True)


class Cleanup(Record, Base):
    __tablename__ = "eval_cleanup"
    resource = sa.Column(sa.ForeignKey("eval_resources.id"), index=True)


tables = [Dataset, Version, Experiment, Trial, Review, Feedback, Resource, Cleanup]
