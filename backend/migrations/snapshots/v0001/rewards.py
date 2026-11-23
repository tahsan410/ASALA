"""Referrals, loyalty, rewards, redemptions, margin checks, releases and return reviews (docs section 9)."""
import uuid
from datetime import datetime
from decimal import Decimal

from sqlalchemy import CheckConstraint, ForeignKey, Index, Numeric, UniqueConstraint, func, text
from sqlalchemy.orm import Mapped, mapped_column

from migrations.snapshots.v0001.base import Base, CreatedAtMixin, fk, one_of, uuid_pk

REFERRAL_STATUSES = ("pending", "qualified", "rejected", "void")
REVIEW_STATUSES = ("auto_ok", "needs_review", "admin_approved", "admin_rejected")
RISK_SIGNALS = ("same_phone", "same_address", "same_payer_last4", "same_device_hash", "rapid_burst")
REWARD_STATUSES = ("earned", "redeemed", "expired", "revoked")
RELEASE_REASON = "order_cancelled_before_delivery"


class ReferralCode(CreatedAtMixin, Base):
    __tablename__ = "referral_codes"
    id: Mapped[uuid.UUID] = uuid_pk()
    customer_id: Mapped[uuid.UUID] = fk("customers.id", unique=True)
    code: Mapped[str] = mapped_column(unique=True)
    status: Mapped[str] = mapped_column(server_default=text("'active'"))
    created_by_staff_id: Mapped[uuid.UUID] = fk("staff_users.id")  # only authorized admins generate codes

    __table_args__ = (one_of("status", ("active", "void"), "status_valid"),)


class Referral(CreatedAtMixin, Base):
    """Never rejected automatically: suspicious cases wait for an admin decision."""

    __tablename__ = "referrals"
    id: Mapped[uuid.UUID] = uuid_pk()
    referral_code_id: Mapped[uuid.UUID] = fk("referral_codes.id")
    referrer_customer_id: Mapped[uuid.UUID] = fk("customers.id")
    referred_customer_id: Mapped[uuid.UUID] = fk("customers.id", unique=True)  # referred only once
    qualifying_order_id: Mapped[uuid.UUID | None] = fk("orders.id", nullable=True, unique=True)
    status: Mapped[str] = mapped_column(server_default=text("'pending'"))
    qualified_at: Mapped[datetime | None]
    review_status: Mapped[str] = mapped_column(server_default=text("'auto_ok'"))
    reviewed_by_staff_id: Mapped[uuid.UUID | None] = fk("staff_users.id", nullable=True)
    reviewed_at: Mapped[datetime | None]
    review_note: Mapped[str | None]
    rejected_reason: Mapped[str | None]

    __table_args__ = (
        one_of("status", REFERRAL_STATUSES, "status_valid"),
        one_of("review_status", REVIEW_STATUSES, "review_status_valid"),
        CheckConstraint("referrer_customer_id <> referred_customer_id", name="no_self_referral"),
        CheckConstraint(
            "review_status NOT IN ('admin_approved', 'admin_rejected')"
            " OR (reviewed_by_staff_id IS NOT NULL AND reviewed_at IS NOT NULL)",
            name="admin_decision_recorded",
        ),
        CheckConstraint("status <> 'rejected' OR review_status = 'admin_rejected'", name="rejected_only_by_admin"),
        CheckConstraint(
            "status <> 'qualified' OR review_status IN ('auto_ok', 'admin_approved')", name="qualified_not_under_review"
        ),
        Index("ix_referrals_referrer_status", "referrer_customer_id", "status"),
    )


class ReferralRiskSignal(CreatedAtMixin, Base):
    """Append-only. Signals only ever set needs_review; they never reject."""

    __tablename__ = "referral_risk_signals"
    id: Mapped[uuid.UUID] = uuid_pk()
    referral_id: Mapped[uuid.UUID] = fk("referrals.id")
    signal_type: Mapped[str]
    detail: Mapped[str | None]

    __table_args__ = (one_of("signal_type", RISK_SIGNALS, "signal_type_valid"),)


class ReferralMilestone(Base):
    """Seed (confirmed): 10 -> 50% off ONE product; 20 -> 75% off THREE; 25 -> ONE free product of FIVE."""

    __tablename__ = "referral_milestones"
    id: Mapped[uuid.UUID] = uuid_pk()
    qualified_count: Mapped[int] = mapped_column(unique=True)
    reward_type: Mapped[str]
    percent_off: Mapped[Decimal | None] = mapped_column(Numeric(5, 2))
    max_products: Mapped[int]
    is_active: Mapped[bool] = mapped_column(server_default=text("true"))

    __table_args__ = (
        one_of("reward_type", ("percent_off_products", "free_product_choice"), "reward_type_valid"),
        CheckConstraint("qualified_count > 0 AND max_products > 0", name="counts_positive"),
        CheckConstraint("percent_off IS NULL OR (percent_off > 0 AND percent_off <= 100)", name="percent_range"),
    )


class ReferralFreeProductOption(Base):
    __tablename__ = "referral_free_product_options"
    milestone_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("referral_milestones.id", ondelete="RESTRICT"), primary_key=True
    )
    variant_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("product_variants.id", ondelete="RESTRICT"), primary_key=True
    )


class LoyaltyRule(Base):
    """Seed (confirmed): 15 units -> 10% off the next 5 products plus one gift box."""

    __tablename__ = "loyalty_rules"
    id: Mapped[uuid.UUID] = uuid_pk()
    qualifying_units: Mapped[int]
    count_mode: Mapped[str] = mapped_column(server_default=text("'units'"))
    percent_off: Mapped[Decimal] = mapped_column(Numeric(5, 2))
    max_products: Mapped[int]
    gift_box: Mapped[bool] = mapped_column(server_default=text("true"))
    is_active: Mapped[bool] = mapped_column(server_default=text("true"))

    __table_args__ = (
        one_of("count_mode", ("units", "orders"), "count_mode_valid"),
        CheckConstraint("qualifying_units > 0 AND max_products > 0", name="counts_positive"),
        CheckConstraint("percent_off > 0 AND percent_off <= 100", name="percent_range"),
    )


class LoyaltyEvent(CreatedAtMixin, Base):
    """Append-only. Reversals are their own rows, so returns never collide with the original earn."""

    __tablename__ = "loyalty_events"
    id: Mapped[uuid.UUID] = uuid_pk()
    customer_id: Mapped[uuid.UUID] = fk("customers.id")
    rule_id: Mapped[uuid.UUID] = fk("loyalty_rules.id")
    event_type: Mapped[str]
    order_item_id: Mapped[uuid.UUID] = fk("order_items.id")
    sales_return_item_id: Mapped[uuid.UUID | None] = fk("sales_return_items.id", nullable=True)
    units: Mapped[int]

    __table_args__ = (
        one_of("event_type", ("earned", "reversed"), "event_type_valid"),
        CheckConstraint("units <> 0", name="units_nonzero"),
        CheckConstraint(
            "(event_type = 'earned' AND units > 0 AND sales_return_item_id IS NULL)"
            " OR (event_type = 'reversed' AND units < 0 AND sales_return_item_id IS NOT NULL)",
            name="earned_or_reversed_shape",
        ),
        Index(
            "uq_loyalty_events_earned",
            "order_item_id",
            "rule_id",
            unique=True,
            postgresql_where=text("event_type = 'earned'"),
        ),
        Index(
            "uq_loyalty_events_reversed",
            "sales_return_item_id",
            "rule_id",
            unique=True,
            postgresql_where=text("event_type = 'reversed'"),
        ),
        Index("ix_loyalty_events_customer_rule", "customer_id", "rule_id"),
    )


class RewardEligibleVariant(Base):
    __tablename__ = "reward_eligible_variants"
    program: Mapped[str] = mapped_column(primary_key=True)
    variant_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("product_variants.id", ondelete="RESTRICT"), primary_key=True
    )

    __table_args__ = (one_of("program", ("referral", "loyalty"), "program_valid"),)


class CustomerReward(Base):
    """expires_at = earned_at + reward_expiry_days (90 days), copied when earned. Never extended."""

    __tablename__ = "customer_rewards"
    id: Mapped[uuid.UUID] = uuid_pk()
    customer_id: Mapped[uuid.UUID] = fk("customers.id")
    source_type: Mapped[str]
    source_id: Mapped[uuid.UUID]  # milestone or loyalty rule id (polymorphic, no FK)
    cycle_no: Mapped[int] = mapped_column(server_default=text("1"))
    percent_off: Mapped[Decimal | None] = mapped_column(Numeric(5, 2))
    products_remaining: Mapped[int]
    gift_box_pending: Mapped[bool] = mapped_column(server_default=text("false"))
    status: Mapped[str] = mapped_column(server_default=text("'earned'"))
    earned_at: Mapped[datetime] = mapped_column(server_default=func.now())
    expires_at: Mapped[datetime]

    __table_args__ = (
        one_of("source_type", ("referral_milestone", "loyalty"), "source_type_valid"),
        one_of("status", REWARD_STATUSES, "status_valid"),
        UniqueConstraint("customer_id", "source_type", "source_id", "cycle_no", name="uq_customer_rewards_grant"),
        CheckConstraint("products_remaining >= 0", name="products_remaining_nonnegative"),
        CheckConstraint("cycle_no >= 1", name="cycle_positive"),
        CheckConstraint("expires_at > earned_at", name="expires_after_earned"),
        Index("ix_customer_rewards_customer_status", "customer_id", "status"),
    )


class RewardRedemption(Base):
    """Append-only."""

    __tablename__ = "reward_redemptions"
    id: Mapped[uuid.UUID] = uuid_pk()
    reward_id: Mapped[uuid.UUID] = fk("customer_rewards.id")
    order_id: Mapped[uuid.UUID] = fk("orders.id")
    order_item_id: Mapped[uuid.UUID] = fk("order_items.id", unique=True)
    discount_amount: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    products_used: Mapped[int]
    gift_box_used: Mapped[bool] = mapped_column(server_default=text("false"))
    redeemed_at: Mapped[datetime] = mapped_column(server_default=func.now())

    __table_args__ = (
        CheckConstraint("discount_amount > 0", name="discount_positive"),
        CheckConstraint("products_used > 0", name="products_used_positive"),
        Index("ix_reward_redemptions_order", "order_id"),
    )


class OrderRewardMarginCheck(Base):
    """Evaluated once, at submission, for the WHOLE order. Never re-evaluated. Append-only.
    Margin = (net product revenue - FIFO COGS) / net product revenue x 100, delivery excluded."""

    __tablename__ = "order_reward_margin_checks"
    id: Mapped[uuid.UUID] = uuid_pk()
    order_id: Mapped[uuid.UUID] = fk("orders.id", unique=True)
    reward_id: Mapped[uuid.UUID] = fk("customer_rewards.id")
    basis_version: Mapped[str]
    net_product_revenue: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    fifo_cogs: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    min_margin_percent_applied: Mapped[Decimal] = mapped_column(Numeric(5, 2))
    evaluated_at: Mapped[datetime] = mapped_column(server_default=func.now())

    __table_args__ = (
        CheckConstraint("net_product_revenue > 0", name="revenue_positive"),
        CheckConstraint("fifo_cogs >= 0", name="cogs_nonnegative"),
        CheckConstraint(
            "min_margin_percent_applied >= 0 AND min_margin_percent_applied <= 100", name="minimum_in_range"
        ),
        # exact decimal comparison without dividing
        CheckConstraint(
            "(net_product_revenue - fifo_cogs) * 100 >= min_margin_percent_applied * net_product_revenue",
            name="margin_meets_minimum",
        ),
    )


class OrderRewardMarginCheckLine(Base):
    """The preserved FIFO COGS basis: which lots, how many units, at what cost. Append-only."""

    __tablename__ = "order_reward_margin_check_lines"
    id: Mapped[uuid.UUID] = uuid_pk()
    check_id: Mapped[uuid.UUID] = fk("order_reward_margin_checks.id")
    order_item_id: Mapped[uuid.UUID] = fk("order_items.id")
    lot_id: Mapped[uuid.UUID] = fk("inventory_lots.id")
    quantity: Mapped[int]
    lot_quantity_remaining_before: Mapped[int]
    lot_cost_remaining_before: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    unit_cost: Mapped[Decimal] = mapped_column(Numeric(14, 4))
    cost_amount: Mapped[Decimal] = mapped_column(Numeric(12, 2))

    __table_args__ = (
        UniqueConstraint("check_id", "order_item_id", "lot_id", name="uq_order_reward_margin_check_lines_item_lot"),
        CheckConstraint("quantity > 0", name="quantity_positive"),
        CheckConstraint("lot_quantity_remaining_before >= quantity", name="lot_had_enough_units"),
        CheckConstraint("lot_cost_remaining_before >= 0", name="lot_cost_before_nonnegative"),
        CheckConstraint("unit_cost >= 0 AND cost_amount >= 0", name="costs_nonnegative"),
    )


class RewardReleaseEvent(Base):
    """Automatic release when an order is cancelled before delivery. Append-only, one per redemption.
    The reward's original expiry is preserved; an expired reward stays expired."""

    __tablename__ = "reward_release_events"
    id: Mapped[uuid.UUID] = uuid_pk()
    redemption_id: Mapped[uuid.UUID] = fk("reward_redemptions.id", unique=True)  # no duplicate release
    reward_id: Mapped[uuid.UUID] = fk("customer_rewards.id")
    order_id: Mapped[uuid.UUID] = fk("orders.id")
    reason: Mapped[str]
    products_released: Mapped[int]
    gift_box_released: Mapped[bool] = mapped_column(server_default=text("false"))
    expires_at_preserved: Mapped[datetime]
    status_after: Mapped[str]
    actor_staff_id: Mapped[uuid.UUID | None] = fk("staff_users.id", nullable=True)
    actor_system: Mapped[str | None]
    released_at: Mapped[datetime] = mapped_column(server_default=func.now())

    __table_args__ = (
        CheckConstraint(f"reason = '{RELEASE_REASON}'", name="reason_is_cancellation"),
        CheckConstraint("products_released > 0", name="products_positive"),
        one_of("status_after", ("earned", "expired"), "status_after_valid"),
        CheckConstraint("num_nonnulls(actor_staff_id, actor_system) = 1", name="exactly_one_actor"),
    )


class RewardReturnReview(CreatedAtMixin, Base):
    """A returned order NEVER reinstates a reward automatically: an admin decides.
    Reinstatement preserves the original expiry date."""

    __tablename__ = "reward_return_reviews"
    id: Mapped[uuid.UUID] = uuid_pk()
    redemption_id: Mapped[uuid.UUID] = fk("reward_redemptions.id")
    order_id: Mapped[uuid.UUID] = fk("orders.id")
    sales_return_id: Mapped[uuid.UUID | None] = fk("sales_returns.id", nullable=True)  # NULL: returned before delivery
    status: Mapped[str] = mapped_column(server_default=text("'pending'"))
    products_reinstated: Mapped[int | None]
    decided_by_staff_id: Mapped[uuid.UUID | None] = fk("staff_users.id", nullable=True)
    decided_at: Mapped[datetime | None]
    note: Mapped[str | None]

    __table_args__ = (
        one_of("status", ("pending", "reinstated", "declined"), "status_valid"),
        CheckConstraint(
            "status = 'pending' OR (decided_by_staff_id IS NOT NULL AND decided_at IS NOT NULL)",
            name="decision_recorded",
        ),
        CheckConstraint(
            "(status = 'reinstated') = (products_reinstated IS NOT NULL AND products_reinstated > 0)",
            name="reinstated_has_products",
        ),
        # NULL-safe uniqueness
        Index(
            "uq_reward_return_reviews_return",
            "redemption_id",
            "sales_return_id",
            unique=True,
            postgresql_where=text("sales_return_id IS NOT NULL"),
        ),
        Index(
            "uq_reward_return_reviews_predelivery",
            "redemption_id",
            unique=True,
            postgresql_where=text("sales_return_id IS NULL"),
        ),
    )
