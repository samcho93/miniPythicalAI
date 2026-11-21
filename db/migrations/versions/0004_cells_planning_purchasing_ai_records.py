"""cells (1-4 machines), production schedules, purchasing, AI records

Revision ID: 0004
Revises: 0003
Create Date: 2026-11-22 00:11:31
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = '0004'
down_revision: str | None = '0003'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

NOW = sa.text('(CURRENT_TIMESTAMP)')


def upgrade() -> None:
    op.create_table(
        'line_cell',
        sa.Column('cell_no', sa.Integer(), autoincrement=False, nullable=False),
        sa.Column('active', sa.Boolean(), nullable=False),
        sa.Column('product_item_code', sa.String(length=40), nullable=True),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=NOW, nullable=False),
        sa.PrimaryKeyConstraint('cell_no', name=op.f('pk_line_cell')),
    )
    op.create_table(
        'production_schedule',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('schedule_no', sa.String(length=40), nullable=False),
        sa.Column('name', sa.String(length=120), nullable=False),
        sa.Column('plan_date', sa.Date(), nullable=False),
        sa.Column('status', sa.String(length=20), nullable=False),
        sa.Column('shift_hours', sa.Double(), nullable=False),
        sa.Column('source', sa.String(length=20), nullable=False),
        sa.Column('allocation', sa.JSON(), nullable=True),
        sa.Column('note', sa.Text(), nullable=True),
        sa.Column('created_by', sa.String(length=80), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=NOW, nullable=False),
        sa.Column('released_at', sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_production_schedule')),
        sa.UniqueConstraint('schedule_no', name=op.f('uq_production_schedule_schedule_no')),
    )
    op.create_index(op.f('ix_production_schedule_plan_date'), 'production_schedule',
                    ['plan_date'])
    op.create_index(op.f('ix_production_schedule_status'), 'production_schedule', ['status'])
    op.create_table(
        'supplier',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('code', sa.String(length=40), nullable=False),
        sa.Column('name', sa.String(length=120), nullable=False),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_supplier')),
        sa.UniqueConstraint('code', name=op.f('uq_supplier_code')),
    )
    op.create_table(
        'purchase_order',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('po_no', sa.String(length=40), nullable=False),
        sa.Column('supplier_id', sa.Integer(), nullable=False),
        sa.Column('item_id', sa.Integer(), nullable=False),
        sa.Column('qty', sa.Integer(), nullable=False),
        sa.Column('received_qty', sa.Integer(), nullable=False),
        sa.Column('status', sa.String(length=20), nullable=False),
        sa.Column('due_date', sa.Date(), nullable=True),
        sa.Column('source', sa.String(length=20), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=NOW, nullable=False),
        sa.Column('received_at', sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(['item_id'], ['item.id'],
                                name=op.f('fk_purchase_order_item_id_item')),
        sa.ForeignKeyConstraint(['supplier_id'], ['supplier.id'],
                                name=op.f('fk_purchase_order_supplier_id_supplier')),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_purchase_order')),
        sa.UniqueConstraint('po_no', name=op.f('uq_purchase_order_po_no')),
    )
    op.create_index(op.f('ix_purchase_order_item_id'), 'purchase_order', ['item_id'])
    op.create_index(op.f('ix_purchase_order_status'), 'purchase_order', ['status'])
    op.create_index(op.f('ix_purchase_order_supplier_id'), 'purchase_order', ['supplier_id'])
    op.create_table(
        'pdm_analysis',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=NOW, nullable=False),
        sa.Column('scope', sa.JSON(), nullable=False),
        sa.Column('provider', sa.String(length=40), nullable=False),
        sa.Column('model', sa.String(length=80), nullable=False),
        sa.Column('status', sa.String(length=20), nullable=False),
        sa.Column('context', sa.JSON(), nullable=False),
        sa.Column('result', sa.JSON(), nullable=True),
        sa.Column('note', sa.Text(), nullable=True),
        sa.Column('error', sa.String(length=400), nullable=True),
        sa.Column('latency_ms', sa.Integer(), nullable=True),
        sa.Column('input_tokens', sa.Integer(), nullable=True),
        sa.Column('output_tokens', sa.Integer(), nullable=True),
        sa.Column('requested_by', sa.String(length=80), nullable=False),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_pdm_analysis')),
    )
    op.create_index(op.f('ix_pdm_analysis_created_at'), 'pdm_analysis', ['created_at'])
    op.create_table(
        'ai_conversation',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('channel', sa.String(length=20), nullable=False),
        sa.Column('title', sa.String(length=200), nullable=False),
        sa.Column('messages', sa.JSON(), nullable=False),
        sa.Column('created_by', sa.String(length=80), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=NOW, nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=NOW, nullable=False),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_ai_conversation')),
    )
    op.create_index(op.f('ix_ai_conversation_channel'), 'ai_conversation', ['channel'])
    op.create_index(op.f('ix_ai_conversation_created_at'), 'ai_conversation', ['created_at'])

    # multi-cell: the same PLC tag / vision track id exists once per cell
    with op.batch_alter_table('plc_tag_log', recreate='always') as batch:
        batch.drop_constraint('pk_plc_tag_log', type_='primary')
        batch.create_primary_key('pk_plc_tag_log', ['ts', 'tag', 'line_id'])
    with op.batch_alter_table('vision_detection', recreate='always') as batch:
        batch.drop_constraint('pk_vision_detection', type_='primary')
        batch.create_primary_key('pk_vision_detection', ['ts', 'track_id', 'equipment_id'])
    with op.batch_alter_table('fault_injection_event') as batch:
        batch.add_column(sa.Column('blind', sa.Boolean(), server_default='0', nullable=False))
    with op.batch_alter_table('item') as batch:
        batch.add_column(sa.Column('color', sa.String(length=10), nullable=True))
        batch.add_column(sa.Column('unit_cost', sa.Integer(), server_default='0', nullable=False))
        batch.add_column(sa.Column('safety_stock', sa.Integer(), server_default='0',
                                   nullable=False))
        batch.add_column(sa.Column('lead_time_days', sa.Integer(), server_default='0',
                                   nullable=False))
    with op.batch_alter_table('production_plan') as batch:
        batch.add_column(sa.Column('schedule_id', sa.Integer(), nullable=True))
        batch.add_column(sa.Column('due_date', sa.Date(), nullable=True))
        batch.add_column(sa.Column('priority', sa.Integer(), server_default='3', nullable=False))
        batch.add_column(sa.Column('work_order_nos', sa.JSON(), nullable=True))
        batch.create_index(batch.f('ix_production_plan_schedule_id'), ['schedule_id'])
        batch.create_foreign_key(batch.f('fk_production_plan_schedule_id_production_schedule'),
                                 'production_schedule', ['schedule_id'], ['id'])
    with op.batch_alter_table('sales_order') as batch:
        batch.add_column(sa.Column('priority', sa.Integer(), server_default='3', nullable=False))
    with op.batch_alter_table('sales_order_line') as batch:
        batch.add_column(sa.Column('unit_price', sa.Integer(), server_default='0', nullable=False))
    with op.batch_alter_table('work_order') as batch:
        batch.add_column(sa.Column('cell_no', sa.Integer(), nullable=True))
        batch.add_column(sa.Column('seq', sa.Integer(), server_default='0', nullable=False))
        batch.add_column(sa.Column('priority', sa.Integer(), server_default='3', nullable=False))
        batch.add_column(sa.Column('planned_start', sa.DateTime(timezone=True), nullable=True))
        batch.add_column(sa.Column('planned_end', sa.DateTime(timezone=True), nullable=True))
        batch.create_index(batch.f('ix_work_order_cell_no'), ['cell_no'])


def downgrade() -> None:
    with op.batch_alter_table('work_order') as batch:
        batch.drop_index(batch.f('ix_work_order_cell_no'))
        for col in ('planned_end', 'planned_start', 'priority', 'seq', 'cell_no'):
            batch.drop_column(col)
    with op.batch_alter_table('sales_order_line') as batch:
        batch.drop_column('unit_price')
    with op.batch_alter_table('sales_order') as batch:
        batch.drop_column('priority')
    with op.batch_alter_table('production_plan') as batch:
        batch.drop_constraint(batch.f('fk_production_plan_schedule_id_production_schedule'),
                              type_='foreignkey')
        batch.drop_index(batch.f('ix_production_plan_schedule_id'))
        for col in ('work_order_nos', 'priority', 'due_date', 'schedule_id'):
            batch.drop_column(col)
    with op.batch_alter_table('item') as batch:
        for col in ('lead_time_days', 'safety_stock', 'unit_cost', 'color'):
            batch.drop_column(col)
    with op.batch_alter_table('fault_injection_event') as batch:
        batch.drop_column('blind')
    with op.batch_alter_table('vision_detection', recreate='always') as batch:
        batch.drop_constraint('pk_vision_detection', type_='primary')
        batch.create_primary_key('pk_vision_detection', ['ts', 'track_id'])
    with op.batch_alter_table('plc_tag_log', recreate='always') as batch:
        batch.drop_constraint('pk_plc_tag_log', type_='primary')
        batch.create_primary_key('pk_plc_tag_log', ['ts', 'tag'])
    op.drop_index(op.f('ix_ai_conversation_created_at'), table_name='ai_conversation')
    op.drop_index(op.f('ix_ai_conversation_channel'), table_name='ai_conversation')
    op.drop_table('ai_conversation')
    op.drop_index(op.f('ix_pdm_analysis_created_at'), table_name='pdm_analysis')
    op.drop_table('pdm_analysis')
    op.drop_index(op.f('ix_purchase_order_supplier_id'), table_name='purchase_order')
    op.drop_index(op.f('ix_purchase_order_status'), table_name='purchase_order')
    op.drop_index(op.f('ix_purchase_order_item_id'), table_name='purchase_order')
    op.drop_table('purchase_order')
    op.drop_table('supplier')
    op.drop_index(op.f('ix_production_schedule_status'), table_name='production_schedule')
    op.drop_index(op.f('ix_production_schedule_plan_date'), table_name='production_schedule')
    op.drop_table('production_schedule')
    op.drop_table('line_cell')
