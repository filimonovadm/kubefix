"""Every image kubefix runs, pinned by tag and multi-arch digest."""

NODE = (
    'kindest/node:v1.37.0@sha256:'
    'a1ed56cfb0e7b93589bdf97c8cd566405a265939e3620fc4f5de89adff580ae5')
PYTHON = (
    'python:3.14-alpine@sha256:'
    '9d944bbbe74e157fd2489f44c5217fdf29c5edde90a11f1a99626570ae0ce193')
TRAEFIK = (
    'traefik:v3.8.3@sha256:'
    '1b619d8d1a5b81c0669c88bb131d09e8fbf578f5105e6d4bc516121ef7db0a09')
