from psycopg2._psycopg import Boolean

from odoo import fields, models, api

from odoo.addons.resource.models.utils import Intervals
from collections import defaultdict
from datetime import datetime, time, timedelta
from odoo.osv import expression
import pytz
import logging
_logger = logging.getLogger(__name__)
class HrPayslip(models.Model):
    _inherit = 'hr.payslip'


    attendance_ids = fields.One2many('hr.attendance', 'slip_id')
    attendance_machine_id = fields.Char(string="Attendance Machine ID", related='employee_id.attendance_machine_id')
    # Lateness Deductions
    edit_lateness_manually = fields.Boolean(string='Edit Manually', default=False,tracking=True)
    deducted_lateness_days = fields.Float(string='Deducted Lateness Days',default=0,tracking=True,compute='_compute_lateness_days',store=True)
    deducted_lateness_hours = fields.Float(string='Deducted Lateness Hours',default=0,tracking=True,store=True)
    deducted_lateness_amount = fields.Float(string='Deducted Lateness Amount',default=0,tracking=True)
    actual_deducted_lateness_amount = fields.Float(string='Actual Deducted Lateness Amount',tracking=True)
    ##############################


    # Absence Deductions
    absence = fields.Selection(related='contract_id.absence', string='Absence', store=True)
    # Absence Day
    edit_manually = fields.Boolean(string='Edit Manually', default=False,tracking=True)
    deducted_absence_days = fields.Float(string='Total Deducted Absence Days', default=0,tracking=True,compute='_compute_absence_days',store=True)
    deducted_absence_amount = fields.Float(string='Deducted Absence Amount', default=0,tracking=True,compute='_calculate_absence_deducted_amount',store=True)
    # Absence Day and half
    edit_manually_absence_actual = fields.Boolean(string='Edit Manually', default=False,tracking=True)
    actual_deducted_absence_days = fields.Float(string='Actual Deducted Absence Days', default=0, tracking=True,compute='_compute_actual_absence_days',store=True)
    edit_manually_absence_extra = fields.Boolean(string='Edit Manually', default=False,tracking=True)
    extra_deducted_absence_days = fields.Float(string='Extra Deducted Absence Days', default=0, tracking=True,compute='_compute_actual_absence_days',store=True)
    ###########################

    # Public Holidays Bouns
    number_of_public_holidays = fields.Float(string='Number of Public Holidays', default=0, tracking=True,compute='_compute_public_holidays')
    total_bonus_public_holiday = fields.Float(string='Bonus Public Holiday', default=0, tracking=True,compute='_compute_public_holidays')
    ##########################


    # Early Leave Deductions
    edit_manually_early_leave = fields.Boolean(string='Edit Manually', default=False,tracking=True)
    early_leave_hours = fields.Float(string='Early Leave Hours', default=0,tracking=True,store=True)
    early_leave_amount = fields.Float(string='Early Leave Amount', default=0,tracking=True,store=True)
    # actual_early_leave_amount = fields.Float(string='Actual Early Leave Amount', default=0,tracking=True,compute='_compute_actual_early_leave_amount',store=True)
    #######################

    overtime_hours = fields.Float(string='Overtime Hours', default=0,compute='_compute_overtime_hours',tracking=True)
    lateness_policy = fields.Selection(related='contract_id.lateness_policy', string='Lateness Policy', store=True)
    weekly_reward = fields.Float(string='Weekly Reward', compute='_compute_weekly_reward', store=True)
    total_attendance_days=fields.Integer(string="Total Attendance Days", compute='_compute_weekly_reward', store=True)


    parent_department = fields.Many2one(related='department_id.parent_id', string='Parent Department', store=True)

    # Flexible Hours Rules
    flexible_hours_deducted_hours = fields.Float(string='Deducted Hours for Flexible Schedule',
                                                 compute='_compute_hours_flexible_hours', store=True,tracking=True)
    flexible_hours_overtime_hours = fields.Float(string='Overtime Hours for Flexible Schedule',
                                                 compute='_compute_hours_flexible_hours', store=True,tracking=True)
    flexible_hours_deducted_days = fields.Float(string='Deducted Days for Flexible Schedule',store=True,tracking=True,compute='_compute_hours_flexible_hours')
    is_flexible_hours = fields.Boolean(string='Is Flexible Hours', default=False, tracking=True,
                                       compute='_compute_is_flexible_hours')
    edit_manually_deducted_days = fields.Boolean(string='Edit Manually', default=False, tracking=True)
    edit_manually_deducted_hours = fields.Boolean(string='Edit Manually', default=False, tracking=True)



    @api.constrains('deducted_lateness_days')
    def _compute_lateness_hours(self):
        for rec in self:
            rec.deducted_lateness_hours = rec.deducted_lateness_days *rec.contract_id.resource_calendar_id.hours_per_day

    @api.depends('contract_id', 'employee_id')
    def _compute_is_flexible_hours(self):
        for rec in self:
            if rec.contract_id.resource_calendar_id.flexible_hours:
                rec.is_flexible_hours = True
            else:
                rec.is_flexible_hours = False

    @api.depends('employee_id','contract_id','attendance_ids','contract_id.resource_calendar_id','is_flexible_hours')
    def _compute_hours_flexible_hours(self):
        for rec in self:
            if rec.is_flexible_hours:
                days_attendance_grouped = self.env['hr.attendance'].read_group(
                    domain=[('id', 'in', rec.attendance_ids.ids), ('check_out', '!=', False),('in_mode','!=','technical')],
                    fields=['check_in:min', 'check_out:max', 'worked_hours:sum','validated_overtime_hours:sum'],
                    groupby=['check_in:day'],
                    orderby='check_in:day asc',
                    lazy=False)
                days_absence_deducted_day_day = len(rec.attendance_ids.filtered(lambda r: r.in_mode == 'technical' and r.absence == 'day_day'))
                days_absence_deducted_day_by_day_half = len(rec.attendance_ids.filtered(lambda r: r.in_mode == 'technical' and r.absence == 'day_by_day_half')) * 1.5
                total_deducted_hours = 0
                total_overtime_hours = 0

                for day in days_attendance_grouped:
                    worked_hours = day.get('worked_hours')
                    diff_hours = (worked_hours - rec.contract_id.resource_calendar_id.hours_per_day)
                    if diff_hours < 0 and day.get('in_mode') != 'technical':
                        approved_permission_hours = 0
                        print("day",day.get('check_in'))
                        time_offs = self.env['hr.leave'].search([
                            ('employee_id', '=', rec.employee_id.id),
                            ('state', '=', 'validate'),
                            '|',
                            ('request_unit_hours', '=', True),  # Custom hours time off
                            ('request_unit_half', '=', True),  # half day time off
                            ('request_date_from', '=', day.get('check_in').date()),
                        ])
                        if time_offs:
                            for time_off in time_offs:
                                approved_permission_hours += time_off.number_of_hours
                        # print("approved_permission_hours:", approved_permission_hours)
                        if diff_hours + approved_permission_hours < 0:
                            # print("abs(diff_hours + approved_permission_hours)",abs(diff_hours + approved_permission_hours))
                            total_deducted_hours += abs(diff_hours + approved_permission_hours)
                        # else:
                            # print("diff_hours", diff_hours)
                        # total_deducted_hours += abs(day.get('validated_overtime_hours'))

                    else:
                        total_overtime_hours += diff_hours

                if not rec.edit_manually_deducted_hours:
                    rec.flexible_hours_deducted_hours = total_deducted_hours
                rec.flexible_hours_overtime_hours = total_overtime_hours
                if not rec.edit_manually_deducted_days:
                    rec.flexible_hours_deducted_days = days_absence_deducted_day_day + days_absence_deducted_day_by_day_half
                # print("total_absence_days",total_absence_days)
            else:
                rec.flexible_hours_deducted_hours = 0.0
                rec.flexible_hours_overtime_hours = 0.0
                rec.flexible_hours_deducted_days = 0.0



    def compute_sheet(self):
        print("self",self)
        self=self.filtered(lambda x:x.state not in ['done','paid','cancel'])
        print("self after", self)
        self._get_attendance_by_payslip()
        self._compute_lateness_days()
        self._calculate_lateness_deducted_amount()
        # self._compute_absence_days()
        # self._calculate_absence_deducted_amount()
        self._compute_public_holidays()
        self._compute_overtime_hours()
        self._compute_early_leave_hours()
        self._compute_weekly_reward()

        super(HrPayslip, self).compute_sheet()

        return True




    @api.depends('attendance_ids','contract_id.weekly_reward')
    def _compute_weekly_reward(self):
        for rec in self:
            if rec.attendance_ids:
                attendance_days = rec.attendance_ids.filtered(lambda r: r.first_attendance)
                if len(attendance_days) > 0:
                    week_reward_value = rec.contract_id.weekly_reward
                    number_of_worked_days = len(set(rec.contract_id.resource_calendar_id.attendance_ids.filtered(
                        lambda r: not r.work_entry_type_id.is_leave).mapped('dayofweek')))
                    rec.total_attendance_days=len(attendance_days)
                    if number_of_worked_days:
                        daily_reward = week_reward_value / number_of_worked_days
                    else:
                        _logger.info("number_of_worked_days is zero %s", rec.id)
                        daily_reward = 0
                    total_reward = daily_reward * len(attendance_days)
                    rec.weekly_reward = total_reward
            else:
                rec.weekly_reward = 0


    def update_last_record_check_out_early_leave(self,last_record_check_out_early_leave,early_leave_deducted):
        if last_record_check_out_early_leave:
            last_record_check_out_early_leave.sudo().write({
                'early_leave_deduction':early_leave_deducted,
            })


    @api.depends('attendance_ids','is_flexible_hours','edit_manually_early_leave')
    def _compute_early_leave_hours(self):
        for rec in self:
            if rec.attendance_ids and rec.contract_id.apply_early_leaving and not rec.is_flexible_hours:
                user_tz = pytz.timezone(self.env.user.tz or 'UTC')
                # get attendance grouped by day with min check in and max check out
                days_attendance_grouped = self.env['hr.attendance'].read_group(
                    domain=[('id', 'in', rec.attendance_ids.ids), ('check_out', '!=', False),
                            ('in_mode', '!=', 'technical')],
                    fields=['check_in:min', 'check_out:max', 'worked_hours:sum'],
                    groupby=['check_in:day'],
                    orderby='check_in:day asc',
                    lazy=False)
                # print("days_attendance_grouped", days_attendance_grouped)
                early_leave_deducted = 0

                for g in days_attendance_grouped:
                    # print("days_attendance_grouped", g)
                    last_check_out = g.get('check_out')

                    # print("last_check_out", last_check_out)
                    # print("last_check_out_record_attendance", last_check_out_record_attendance)

                    # print("worked_hours", g.get('worked_hours'))
                    check_in_local = g.get('check_in').replace(tzinfo=pytz.UTC).astimezone(user_tz) if g.get(
                        'check_in') else None
                    check_out_local = g.get('check_out').replace(tzinfo=pytz.UTC).astimezone(
                        user_tz) if g.get('check_out') else None
                    # print("check_out_local",check_out_local)
                    last_check_out_float = (
                                                   (check_out_local.hour * 3600) +
                                                   (check_out_local.minute * 60) +
                                                   check_out_local.second
                                           ) / 3600
                    # print("last_check_out_float1", last_check_out_float)
                    next_attendance = self.env['hr.attendance'].search_read([
                        ('id', 'in', rec.attendance_ids.ids),
                        ('check_in', '>=', g.get('check_out')),
                        ('check_in', '<=', fields.Datetime.to_datetime(g.get('check_out')) + timedelta(minutes=30)),
                        ('in_mode', '!=', 'technical'),
                    ],['check_in'], limit=1)
                    if next_attendance:
                        continue
                        # Get the default hour_to from working schedule
                    if rec.contract_id.resource_calendar_id.is_day_shift_intersected:
                        hour_to = min(rec.contract_id.resource_calendar_id.attendance_ids.filtered(
                            lambda r: r.dayofweek == str(check_out_local.date().weekday())).mapped('hour_to') or [20])
                    else:
                        if check_out_local.date() > check_in_local.date():
                            print("check_out_local", check_in_local,check_out_local)
                            continue
                        hour_to = max(rec.contract_id.resource_calendar_id.attendance_ids.filtered(
                            lambda r: r.dayofweek == str(check_in_local.date().weekday())).mapped('hour_to') or [20])

                    # print("hour_to (original)", hour_to)

                    # Check for custom hour time off on this date
                    # Adjust this query based on your time off model structure
                    # date_start = check_in_local.date()
                    # date_end = check_out_local.date()

                    # Find time offs for this specific date
                    time_offs = self.env['hr.leave'].search([
                        ('employee_id', '=', rec.employee_id.id),
                        ('state', '=', 'validate'),
                        ('request_unit_hours', '=', True),  # Custom hours time off
                        ('request_date_from', '=', check_in_local.date()),
                    ])

                    # Calculate total approved custom hours for this day
                    approved_early_leave_hours = 0
                    if time_offs:
                        for time_off in time_offs:
                            # Convert time off dates to local timezone
                            # time_off_start = pytz.UTC.localize(time_off.date_from).astimezone(user_tz)
                            # time_off_end = pytz.UTC.localize(time_off.date_to).astimezone(user_tz)

                            # Check if time off is on the same day
                            if time_off.request_unit_hours and time_off.request_date_from == check_in_local.date():
                                time_off_start_float = float(time_off.request_hour_from)
                                time_off_end_float = float(time_off.request_hour_to)
                                print("time_off_start_float",time_off_start_float,time_off_end_float)                     #16.491944444444446
                                if (time_off_start_float >= last_check_out_float ) or (last_check_out_float >= time_off_start_float and last_check_out_float <= time_off_end_float):
                                    approved_early_leave_hours += (time_off_end_float - time_off_start_float)
                                    print("approved_early_leave_hours", approved_early_leave_hours)
                            elif time_off.request_unit_half and time_off.request_date_from == check_in_local.date():
                                date_from_tz = pytz.UTC.localize(time_off.date_from).astimezone(user_tz)
                                date_to_tz = pytz.UTC.localize(time_off.date_to).astimezone(user_tz)
                                time_off_start_float = ((date_from_tz.hour * 60) + date_from_tz.minute) / 60
                                time_off_end_float = ((date_to_tz.hour * 60) + date_to_tz.minute) / 60
                                if round(time_off_start_float, 1) >= round(last_check_out_float, 1) and round(
                                        last_check_out_float, 1) <= hour_to:
                                    approved_early_leave_hours += (time_off_end_float - time_off_start_float)
                    adjusted_hour_to = hour_to - approved_early_leave_hours - rec.contract_id.resource_calendar_id.tolerance_deducted_early_leave_minutes / 60
                    # print("approved_early_leave_hours", approved_early_leave_hours)
                    # print("adjusted_hour_to", adjusted_hour_to)
                    # print("")
                    # Calculate early leave with adjusted hour_to
                    if last_check_out_float < adjusted_hour_to:
                        print("check_out_local", check_in_local,check_out_local)
                        print("adjusted_hour_to",adjusted_hour_to)
                        print("last_check_out_float", last_check_out_float)
                        number_of_hours_early_leave = (adjusted_hour_to - last_check_out_float)
                        minimum_number_of_hours_early_leave = min(number_of_hours_early_leave, rec.contract_id.resource_calendar_id.hours_per_day)
                        last_check_out_record_attendance = self.env['hr.attendance'].search_fetch([
                            ('id', 'in', rec.attendance_ids.ids),
                            ('check_out', '=', last_check_out),
                            ('in_mode', '!=', 'technical'),
                        ], field_names=['id'], limit=1)
                        self.update_last_record_check_out_early_leave(last_check_out_record_attendance, minimum_number_of_hours_early_leave)
                        print("minimum_number_of_hours_early_leave",minimum_number_of_hours_early_leave)
                        early_leave_deducted += minimum_number_of_hours_early_leave
                        print("early_leave_deducted",early_leave_deducted)
                        # print("grouped attendance", g)
                        # print("number_of_minutes_early", early_leave_deducted)

                if not rec.edit_manually_early_leave:
                    rec.early_leave_hours = early_leave_deducted
                rec.early_leave_amount = rec.early_leave_hours * rec.contract_id.hourly_rate
                # rec.actual_early_leave_amount = rec.early_leave_amount
            else:
                rec.early_leave_hours = 0
                rec.early_leave_amount = 0
                # rec.actual_early_leave_amount = 0

    @api.depends('attendance_ids','is_flexible_hours')
    def _compute_overtime_hours(self):
        for rec in self:
            if rec.attendance_ids and not rec.is_flexible_hours:
                overtime_hours = sum(rec.attendance_ids.filtered(lambda o: o.overtime_hours>0).mapped('overtime_hours'))
                # print("overtime_hours:", overtime_hours)
                rec.overtime_hours = overtime_hours
            else:
                rec.overtime_hours = 0



    @api.depends('attendance_ids')
    def _compute_public_holidays(self):
        for rec in self:
            number_of_public_holidays = rec.attendance_ids.filtered(lambda r: r.is_public_holiday)
            # print("Number of Public Holidays:", len(number_of_public_holidays))
            if len(number_of_public_holidays) > 0:
                rec.number_of_public_holidays = len(number_of_public_holidays)
                rec.total_bonus_public_holiday = rec.number_of_public_holidays * rec.employee_id.contract_id.bonus_public_holiday
            else:
                rec.number_of_public_holidays = 0
                rec.total_bonus_public_holiday = 0


    def action_open_attendances(self):
        action=super().action_open_attendances()

        action['context']['group_by']=['employee_id']

        return action
    @api.depends('attendance_ids','edit_manually','is_flexible_hours','absence')
    def _compute_absence_days(self):
        for rec in self:
            if rec.absence == 'day_day':
                if rec.edit_manually:
                    continue
                if rec.attendance_ids and not rec.is_flexible_hours:
                    attendance_absence_deducted_day_by_day = self.env['hr.attendance'].search_count(
                        domain=[
                            ('id','in',rec.attendance_ids.ids),
                            ('in_mode','=','technical'),
                            ('absence','=','day_day')
                        ]
                    )
                    # attendance_absence_deducted_day_by_day_half = self.env['hr.attendance'].search_count(
                    #     domain=[
                    #         ('id', 'in', rec.attendance_ids.ids),
                    #         ('in_mode', '=', 'technical'),
                    #         ('absence', '=', 'day_by_day_half')
                    #     ]
                    # )
                    # total_deducted_days = attendance_absence_deducted_day_by_day + (attendance_absence_deducted_day_by_day_half * 1.5)
                    rec.deducted_absence_days = attendance_absence_deducted_day_by_day
                else:
                    rec.deducted_absence_days = 0
            else:
                rec.deducted_absence_days = 0


    @api.depends('attendance_ids','edit_manually_absence_actual','edit_manually_absence_actual','is_flexible_hours','absence')
    def _compute_actual_absence_days(self):
        for rec in self:
            if rec.absence == 'day_by_day_half':
                if rec.attendance_ids and not rec.is_flexible_hours:
                    attendance_absence_deducted_day_by_day = self.env['hr.attendance'].search_count(
                        domain=[
                            ('id','in',rec.attendance_ids.ids),
                            ('in_mode','=','technical'),
                            ('absence','=','day_day')
                        ]
                    )
                    attendance_absence_deducted_day_by_day_half = self.env['hr.attendance'].search_count(
                        domain=[
                            ('id', 'in', rec.attendance_ids.ids),
                            ('in_mode', '=', 'technical'),
                            ('absence', '=', 'day_by_day_half')
                        ]
                    )
                    total_deducted_days = attendance_absence_deducted_day_by_day + attendance_absence_deducted_day_by_day_half
                    extra_deducted_days = attendance_absence_deducted_day_by_day_half *0.5
                    if not rec.edit_manually_absence_actual:
                        rec.actual_deducted_absence_days = total_deducted_days

                    if not rec.edit_manually_absence_extra:
                        rec.extra_deducted_absence_days = extra_deducted_days
                else:
                    rec.actual_deducted_absence_days = 0
                    rec.extra_deducted_absence_days = 0
            else:
                rec.actual_deducted_absence_days = 0
                rec.extra_deducted_absence_days = 0

    @api.depends('deducted_absence_days','edit_manually')
    def _calculate_absence_deducted_amount(self):
        for rec in self:
            if rec.deducted_absence_days != 0:
                rec.deducted_absence_amount = rec.deducted_absence_days * rec.contract_id.daily_rate
            else:
                rec.deducted_absence_amount = 0

    @api.depends('attendance_ids','lateness_policy','is_flexible_hours')
    def _compute_lateness_days(self):
        for rec in self:
            if rec.attendance_ids and not rec.is_flexible_hours:
                if rec.lateness_policy == 'no':
                    rec.deducted_lateness_days = 0
                    continue
                if rec.lateness_policy == 'apply_lateness_rules':
                    attendances_deducted_half_day = self.env['hr.attendance'].search_count(domain=[
                        ('id','in',rec.attendance_ids.ids),
                        ('in_mode','=','manual'),
                        ('first_attendance','=',True),
                        ('lateness_deducted','=','half_day'),

                    ])
                    attendances_deducted_quarter_day = self.env['hr.attendance'].search_count(domain=[
                        ('id', 'in', rec.attendance_ids.ids),
                        ('in_mode', '=', 'manual'),
                        ('first_attendance', '=', True),
                        ('lateness_deducted', '=', 'quarter_day'),
                    ])
                    # print("attendences_deducted_half_day",attendances_deducted_half_day)
                    # print("attendances_deducted_quarter_day",attendances_deducted_quarter_day)
                    amount_in_days = (attendances_deducted_half_day*0.5) + (attendances_deducted_quarter_day*0.25)
                    # print("amount_in_days",amount_in_days)
                    if not rec.edit_lateness_manually:
                        rec.deducted_lateness_days = amount_in_days
                    # rec.deducted_lateness_hours = amount_in_days * 24
                elif rec.lateness_policy == 'apply_lateness_hourly_quarter':
                    total_lateness_hours = sum(rec.attendance_ids.filtered(lambda o: o.lateness_deducted_hours>0).mapped('lateness_deducted_hours'))
                    # print("total_lateness_hours:", total_lateness_hours)
                    hours_worked = rec.contract_id.resource_calendar_id.hours_per_day
                    # print("hours_worked:", hours_worked)
                    if hours_worked:
                        lateness_days = (total_lateness_hours / hours_worked) if hours_worked else 0
                    else:
                        lateness_days=0
                        _logger.info('No hours_worked for payslip %s', rec.id  )
                    # Round to nearest quarter day
                    lateness_days_rounded = lateness_days
                    # print("lateness_days_rounded:", lateness_days_rounded)
                    if not rec.edit_lateness_manually:
                        rec.deducted_lateness_days = lateness_days_rounded
                    # rec.deducted_lateness_hours = lateness_days_rounded * 24
            else:
                rec.deducted_lateness_days = 0
                # rec.deducted_lateness_hours = 0


    @api.depends('deducted_lateness_days')
    def _calculate_lateness_deducted_amount(self):
        for rec in self:
            if rec.deducted_lateness_days != 0:
                rec.deducted_lateness_amount = rec.deducted_lateness_days * rec.contract_id.daily_rate
                rec.actual_deducted_lateness_amount = rec.deducted_lateness_amount
            else:
                rec.deducted_lateness_amount = 0
                rec.actual_deducted_lateness_amount = 0





    def _get_attendance_by_payslip(self):
        """
            Find all attendances linked to payslips.

            Note: An attendance is linked to a payslip if it has
            the same employee and the time periods correspond.

            :return: dict with:
                        - key = payslip record
                        - value = attendances recordset linked to payslip
        """
        attendance_by_payslip = defaultdict(lambda: self.env['hr.attendance'])
        slip_by_employee = defaultdict(lambda: self.env['hr.payslip'])
        attendance_domains = []
        for slip in self:
            if slip.contract_id.work_entry_source != 'attendance' and not slip.contract_id.work_with_attendance:
                continue
            slip_by_employee[slip.employee_id.id] |= slip
            attendance_domains.append([
                ('employee_id', '=', slip.employee_id.id),
                ('check_in', '<=', slip.date_to),
                ('check_out', '>=', slip.date_from),
            ])
        attendance_group = self.env['hr.attendance']._read_group(
            expression.OR(attendance_domains),
            groupby=['employee_id', 'check_in:day'],
            aggregates=['id:recordset'],
        )
        for employee, check_in, attendance in attendance_group:
            for slip in slip_by_employee[employee.id]:
                if slip.date_from <= check_in.date() <= slip.date_to:
                    attendance_by_payslip[slip] |= attendance

                    attendance.slip_id = slip.id
        return attendance_by_payslip
