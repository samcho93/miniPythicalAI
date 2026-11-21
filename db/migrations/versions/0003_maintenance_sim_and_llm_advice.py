"""random maintenance points (fault_injection_event columns) and llm_advice

Revision ID: 0003
Revises: 0002
Create Date: 2026-11-21 13:00:00
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = '0003'
down_revision: str | None = '0002'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table('fault_injection_event') as batch:
        batch.add_column(sa.Column('source', sa.String(length=20), nullable=False,
                                   server_default='manual'))
        batch.add_column(sa.Column('ramp_s', sa.Double(), nullable=True))
        batch.add_column(sa.Column('start_severity', sa.Double(), nullable=True))
        batch.add_column(sa.Column('resolved_by_mo_id', sa.Integer(), nullable=True))
        batch.create_index(batch.f('ix_fault_injection_event_source'), ['source'])
        batch.create_foreign_key(
            batch.f('fk_fault_injection_event_resolved_by_mo_id_maintenance_order'),
            'maintenance_order', ['resolved_by_mo_id'], ['id'])

    op.create_table(
        'llm_advice',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True),
                  server_default=sa.text('(CURRENT_TIMESTAMP)'), nullable=False),
        sa.Column('equipment_id', sa.Integer(), nullable=True),
        sa.Column('alert_id', sa.Integer(), nullable=True),
        sa.Column('provider', sa.String(length=40), nullable=False),
        sa.Column('model', sa.String(length=80), nullable=False),
        sa.Column('status', sa.String(length=20), nullable=False),
        sa.Column('context', sa.JSON(), nullable=False),
        sa.Column('prompt', sa.Text(), nullable=False),
        sa.Column('advice', sa.JSON(), nullable=True),
        sa.Column('raw_response', sa.Text(), nullable=True),
        sa.Column('error', sa.String(length=400), nullable=True),
        sa.Column('latency_ms', sa.Integer(), nullable=True),
        sa.Column('input_tokens', sa.Integer(), nullable=True),
        sa.Column('output_tokens', sa.Integer(), nullable=True),
        sa.Column('requested_by', sa.String(length=80), nullable=False),
        sa.ForeignKeyConstraint(['alert_id'], ['pdm_alert.id'],
                                name=op.f('fk_llm_advice_alert_id_pdm_alert')),
        sa.ForeignKeyConstraint(['equipment_id'], ['equipment.id'],
                                name=op.f('fk_llm_advice_equipment_id_equipment')),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_llm_advice')),
    )
    op.create_index(op.f('ix_llm_advice_alert_id'), 'llm_advice', ['alert_id'])
    op.create_index(op.f('ix_llm_advice_equipment_id'), 'llm_advice', ['equipment_id'])


def downgrade() -> None:
    op.drop_index(op.f('ix_llm_advice_equipment_id'), table_name='llm_advice')
    op.drop_index(op.f('ix_llm_advice_alert_id'), table_name='llm_advice')
    op.drop_table('llm_advice')
    with op.batch_alter_table('fault_injection_event') as batch:
        batch.drop_constraint(
            batch.f('fk_fault_injection_event_resolved_by_mo_id_maintenance_order'),
            type_='foreignkey')
        batch.drop_index(batch.f('ix_fault_injection_event_source'))
        batch.drop_column('resolved_by_mo_id')
        batch.drop_column('start_severity')
        batch.drop_column('ramp_s')
        batch.drop_column('source')
