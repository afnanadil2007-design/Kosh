"""Loopback launcher with a disposable, single-phone LAN test mode."""

import argparse
import os
from ipaddress import IPv4Address, IPv4Network
from pathlib import Path
from tempfile import TemporaryDirectory

import uvicorn

from kosh import connections, standing
from kosh.common import DomainError
from kosh.iq_quota import IQQuota
from kosh.main import create_app
from kosh.provider_config import GROQ_CHALLENGER, GROQ_MODEL

parser = argparse.ArgumentParser()
parser.add_argument("--data", type=Path)
parser.add_argument("--port", type=int, default=8765)
parser.add_argument("--demo", action="store_true")
parser.add_argument(
    "--groq-profile", type=Path, help="Directory with private free.env and account.json"
)
parser.add_argument("--phone-demo-bind", type=IPv4Address)
parser.add_argument("--phone-demo-client", type=IPv4Address)
parser.add_argument("--iq-development-run", type=Path, help="Private bounded IQ authorization")
parser.add_argument("--iq-stage", choices=("development", "qualification"))
parser.add_argument("--iq-model", choices=(GROQ_MODEL, GROQ_CHALLENGER))
args = parser.parse_args()
iq = None
if args.iq_development_run or args.iq_stage or args.iq_model:
    if not args.iq_development_run or not args.iq_stage or not args.groq_profile or args.demo:
        parser.error("IQ requires a private run, stage, Groq profile and pre-seeded loopback book.")
    try:
        iq = (IQQuota(args.iq_development_run, model=args.iq_model or GROQ_MODEL), args.iq_stage)
        iq[0].authorize_profile(args.groq_profile)
    except (DomainError, OSError, ValueError):
        parser.error("Check the private IQ authorization and both current account proofs.")
    for key in ("KOSH_RESEARCH_LIVE", "KOSH_GDELT_ENABLED"):
        os.environ[key] = "0"
    # An evaluation has nothing else running. A demonstration keeps its separate news connection.
    if not os.environ.get("KOSH_SYNTHETIC_WALKTHROUGH_RUN"):
        os.environ["KOSH_NEWS_ENABLED"] = "0"
if args.groq_profile:
    if not iq:
        parser.error("Groq requires a verified, bounded IQ session.")
    if not args.data or args.phone_demo_bind or args.phone_demo_client:
        parser.error("Groq requires an explicit synthetic review data directory and loopback.")
    try:
        iq[0].pin_profile(args.groq_profile)
    except (DomainError, OSError, ValueError):
        parser.error("Check the private Groq profile and current Free account proof.")
if args.phone_demo_bind or args.phone_demo_client:
    networks = tuple(
        IPv4Network(cidr) for cidr in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")
    )
    addresses = (args.phone_demo_bind, args.phone_demo_client)
    if (
        args.data
        or args.demo
        or not all(
            address is not None and any(address in net for net in networks) for address in addresses
        )
    ):
        parser.error("Phone demo requires two private IPv4 addresses and a fresh disposable book.")
    for key in (
        "KOSH_OLLAMA_ENABLED",
        "KOSH_FREE_MODEL_ENABLED",
        "KOSH_MODEL_ENABLED",
        "KOSH_ASSISTANT_ENABLED",
        "KOSH_NEWS_ENABLED",
        "KOSH_RESEARCH_LIVE",
        "KOSH_GDELT_ENABLED",
    ):
        os.environ[key] = "0"
    with TemporaryDirectory(prefix="kosh-phone-demo-") as directory:
        host = str(args.phone_demo_bind)
        uvicorn.run(
            create_app(
                Path(directory), phone_demo=(f"{host}:{args.port}", str(args.phone_demo_client))
            ),
            host=host,
            port=args.port,
            access_log=False,
            proxy_headers=False,
        )
    raise SystemExit(0)
connections.start()
uvicorn.run(
    create_app(args.data or Path(".local/kosh"), demo=args.demo, iq=iq or standing.at_start()),
    host="127.0.0.1",
    port=args.port,
    access_log=False,
    proxy_headers=not bool(iq),
)
