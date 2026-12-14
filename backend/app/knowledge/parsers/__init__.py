from dataclasses import dataclass


@dataclass
class Block:
    text: str
    locator: dict
