"""Create image catalog and instances.

Revision ID: 20261203_02
Revises: 20261203_01
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import mysql

revision = '20261203_02'
down_revision = '20261203_01'
branch_labels = None
depends_on = None


def upgrade():
    options = {'mysql_engine': 'InnoDB', 'mysql_charset': 'utf8mb4', 'mysql_collate': 'utf8mb4_0900_ai_ci'}
    op.create_table('container_images',
        sa.Column('id', mysql.BIGINT(unsigned=True), primary_key=True, autoincrement=True),
        sa.Column('display_name', sa.String(100), nullable=False),
        sa.Column('image_ref', sa.String(512), nullable=False, unique=True),
        sa.Column('description', sa.String(500)),
        sa.Column('image_pull_policy', sa.String(16), nullable=False, server_default='IfNotPresent'),
        sa.Column('startup_command', sa.JSON()), sa.Column('startup_args', sa.JSON()),
        sa.Column('is_active', sa.Boolean(), nullable=False, server_default=sa.text('1')),
        sa.Column('created_at', sa.DateTime(), nullable=False, server_default=sa.text('(UTC_TIMESTAMP())')),
        sa.Column('updated_at', sa.DateTime(), nullable=False, server_default=sa.text('(UTC_TIMESTAMP())')), **options)
    op.create_table('instances',
        sa.Column('id', mysql.BIGINT(unsigned=True), primary_key=True, autoincrement=True),
        sa.Column('user_id', mysql.BIGINT(unsigned=True), sa.ForeignKey('users.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('image_id', mysql.BIGINT(unsigned=True), sa.ForeignKey('container_images.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('name', sa.String(40), nullable=False), sa.Column('image_ref', sa.String(512), nullable=False),
        sa.Column('cpu_millicores', mysql.INTEGER(unsigned=True), nullable=False),
        sa.Column('memory_mib', mysql.INTEGER(unsigned=True), nullable=False),
        sa.Column('storage_gib', mysql.INTEGER(unsigned=True), nullable=False),
        sa.Column('deployment_name', sa.String(63), nullable=False, unique=True),
        sa.Column('pvc_name', sa.String(63), nullable=False, unique=True),
        sa.Column('creation_status', sa.String(16), nullable=False, server_default='provisioning'),
        sa.Column('failure_code', sa.String(64)),
        sa.Column('created_at', sa.DateTime(), nullable=False, server_default=sa.text('(UTC_TIMESTAMP())')),
        sa.Column('updated_at', sa.DateTime(), nullable=False, server_default=sa.text('(UTC_TIMESTAMP())')),
        sa.UniqueConstraint('user_id', 'name', name='uq_instances_user_name'), **options)
    op.create_index('ix_instances_user_id', 'instances', ['user_id'])
    op.execute("INSERT INTO container_images (display_name, image_ref, image_pull_policy, startup_command, startup_args) VALUES "
               "('Nginx', 'nginx:latest', 'Always', NULL, NULL), "
               "('Python 3.11', 'python:3.11-slim', 'IfNotPresent', JSON_ARRAY('/bin/sh','-c'), JSON_ARRAY('while true; do sleep 3600; done')), "
               "('Ubuntu 24.04', 'ubuntu:24.04', 'IfNotPresent', JSON_ARRAY('/bin/sh','-c'), JSON_ARRAY('while true; do sleep 3600; done')) "
               "ON DUPLICATE KEY UPDATE image_ref=image_ref")


def downgrade():
    op.drop_table('instances')
    op.drop_table('container_images')
