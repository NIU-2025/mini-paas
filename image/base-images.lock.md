# 基础镜像锁定

2026-12-05 使用 Docker buildx 检查并拉取 linux/amd64，运行容器确认版本。

| 镜像 | 索引 digest | amd64 manifest digest | 实测版本 |
| --- | --- | --- | --- |
| python:3.11.15-slim-bookworm | sha256:d29f48a31a8b408ed19272ca1e7b10ebae13b240a27e862d3d4217c528e2e0c3 | sha256:77923445c077d8eb971b14b2b114a1d9cd4a87edb4c75654820ca4832ee8cb15 | Python 3.11.15 / Debian 12 |
| ubuntu:24.04 | sha256:168a88cc61bdd95c8f871e3903d4e0a525e340c2b28a70dadd6d1503ecc7c391 | sha256:b7521181b30c566b297c6b60a0a59124213353c05552c67c76285ffef2866486 | Ubuntu 24.04.5 LTS |

apt 软件包未锁定；构建后应记录软件包清单和成品 digest。
