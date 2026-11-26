# -*- coding: utf-8 -*-
from odoo import fields, models


class HrLeaveType(models.Model):
    _inherit = 'hr.leave.type'

    include_weekend = fields.Boolean(
        string='Include Weekend', default=False,
        help="If checked, off days are counted in the time off duration:\n"
             "- Flexible schedules: the days ticked on the working schedule.\n"
             "- Other schedules: the working schedule lines whose work entry type is a leave.")
