
from odoo import fields, models, api, _
from odoo.fields import Datetime
from datetime import datetime, time, date
from dateutil.relativedelta import relativedelta
import pytz
from pytz import timezone, utc
from odoo.addons.resource.models.utils import Intervals
from datetime import timedelta
from collections import defaultdict
import logging
_logger = logging.getLogger(__name__)
local_tz = timezone('Africa/Cairo')
import calendar


class HrAttendance(models.Model):
    _inherit = 'hr.attendance'
    first_attendance = fields.Boolean(string='is First Attendance', default=False,
                                      compute='_calculate_first_attendance', store=True)
    lateness_deducted = fields.Selection([('none', 'None'), ('quarter_day', 'Quarter Day'), ('half_day', 'Half Day')],
                                         default='none', string='Lateness Deduction',
                                         compute='_calculate_lateness_deducted', store=True)
    lateness_deducted_hours = fields.Float(string='Lateness Deducted Hours', compute='_compute_lateness_deducted_hours',
                                           store=True,
                                           help="Total number of hours to be deducted due to lateness based on hourly quarter policy.")
    slip_id = fields.Many2one('hr.payslip', string='Slip')
    is_leave = fields.Boolean(default=False, store=True)
    absence = fields.Selection([
        ("no", "No Deduction"),
        ("day_day", "Day by day"),
        ("day_by_day_half", "Day by day and half"),
    ], default='no', string='Absence Deduction')
    is_public_holiday = fields.Boolean(default=False, string='Is Public Holiday', store=True,
                                       compute='_is_public_holiday')
    lateness_policy = fields.Selection(related='employee_id.contract_id.lateness_policy', string='Lateness Policy',
                                       store=True)

    parent_department = fields.Many2one(related='department_id.parent_id', string='Parent Department', store=True)
    in_mode = fields.Selection(tracking=True)
    early_leave_deduction = fields.Float(string='Early Leave Deduction',tracking=True)
    employee_attendance_id=fields.Char(string="Employee Code",related='employee_id.attendance_machine_id',store=True)
    from odoo import fields
    #
    # @api.onchange('check_in', 'employee_id')
    # def _dates_from_log(self):
    #     for rec in self:
    #         if rec.check_in and rec.employee_id:
    #             check_in_date = rec.check_in.date()
    #
    #             log_dates = self.env['hr.attendance.log'].search_read(
    #                 [
    #                     ('employee_id', '=', rec.employee_id.id),
    #                     ('attendance_date', '=', check_in_date),
    #                     ('punch', '=', '0')
    #                 ],
    #                 fields=['time_stamp']
    #             )
    #
    #             localized_logs = []
    #             for ld in log_dates:
    #                 if ld.get('time_stamp'):
    #                     utc_dt = fields.Datetime.from_string(ld['time_stamp'])
    #                     local_dt = fields.Datetime.context_timestamp(rec, utc_dt)
    #                     localized_logs.append(local_dt)
    #
    #             if localized_logs:
    #                 if rec.check_in in localized_logs:
    #                     continue
    #                 else:
    #                     return {
    #                         'warning': {
    #                             'title': _("Warning"),
    #                             'message': _(
    #                                 "Check-in time does not match any log entry.\nLog times: %s"
    #                             ) % ", ".join(str(log) for log in localized_logs)
    #                         }
    #                     }

    # def _update_overtime(self, employee_attendance_dates=None):
    #     """ Disabled: overtime is managed by hr.overtime (this module), not by
    #     Odoo's hr.attendance.overtime. Also avoids the core duplicate-key error on
    #     DST days (e.g. Africa/Cairo, last Thursday of October). """
    #     return

    def write(self, vals):
        validated_work_entries = self.env['hr.work.entry'].sudo().search([('attendance_id', 'in', self.ids), ('state', '=', 'validated')])
        if validated_work_entries:
            # raise UserError(_("This attendance record is linked to a validated working entry. You can't modify it."))
            validated_work_entries.sudo().write({'state': 'draft'})
        new_check_out = vals.get('check_out')
        open_attendances = self.filtered(lambda a: not a.check_out) if new_check_out else self.env['hr.attendance']
        res = super().write(vals)
        if not open_attendances:
            return res
        skip_check = not bool({'check_in', 'check_out', 'employee_id'} & vals.keys())
        start = min(self.mapped('check_in') + [Datetime.from_string(vals.get('check_in', False)) or datetime.max])
        stop = max(self.mapped('check_out') + [Datetime.from_string(vals.get('check_out', False)) or datetime.min])
        with self.env['hr.work.entry']._error_checking(start=start, stop=stop, skip=skip_check, employee_ids=self.employee_id.ids):
            open_attendances._create_work_entries()
        return res

    @api.depends('check_in', 'first_attendance', 'employee_id')
    def _compute_lateness_deducted_hours(self):
        for rec in self:
            if rec.first_attendance and rec.employee_id and rec.employee_id.contract_id.work_with_attendance and rec.employee_id.contract_id.lateness_policy == 'apply_lateness_hourly_quarter' and not rec.employee_id.contract_id.resource_calendar_id.flexible_hours:
                schedule_id = rec.employee_id.resource_calendar_id
                if schedule_id.is_day_shift_intersected:
                    work_from = max(list(sorted(set(schedule_id.attendance_ids.mapped('hour_from')))))
                else:
                    work_from = min(list(sorted(set(schedule_id.attendance_ids.mapped('hour_from')))))
                calendar = rec._get_employee_calendar()
                resource = rec.employee_id.resource_id
                tz = timezone(resource.tz) if not calendar else timezone(calendar.tz)
                """
                check approve lateness timeOff Custom hours 
                """
                check_in_local = rec.check_in.astimezone(tz)
                approved_late_arrival_hours = 0
                time_offs = self.env['hr.leave'].search([
                    ('employee_id', '=', rec.employee_id.id),
                    ('state', '=', 'validate'),
                    '|',
                    ('request_unit_hours', '=', True),  # Custom hours time off
                    ('request_unit_half', '=', True),  # half day time off
                    ('request_date_from', '=', check_in_local.date()),
                ])
                for time_off in time_offs:
                    # Check if time off is on the same day and covers beginning of day
                    if time_off.request_unit_hours:
                        if time_off.request_date_from == check_in_local.date():
                            time_off_start_float = float(time_off.request_hour_from)
                            time_off_end_float = float(time_off.request_hour_to)
                            # If time off starts at or before working hours
                            if time_off_start_float <= work_from and ( time_off.number_of_days !=0 or time_off.number_of_hours !=0):
                                approved_late_arrival_hours += (time_off_end_float - work_from)
                    elif time_off.request_unit_half:
                        if time_off.request_date_from == check_in_local.date():
                            date_from_tz = time_off.date_from.astimezone(tz)
                            date_to_tz = time_off.date_to.astimezone(tz)

                            time_off_start_float = ((date_from_tz.hour * 60) + date_from_tz.minute) / 60
                            time_off_end_float = ((date_to_tz.hour * 60) + date_to_tz.minute) / 60
                            if round(time_off_start_float, 1) <= work_from:
                                # Calculate approved late arrival hours
                                approved_late_arrival_hours += (round(time_off_end_float, 1) - work_from)
                # print("approved_late_arrival_hours",approved_late_arrival_hours)
                working_hour_from = work_from + approved_late_arrival_hours
                # print("work_from",work_from)
                check_in_float = check_in_local.hour + (check_in_local.minute / 60)
                lateness_hours = check_in_float - working_hour_from
                # print("lateness_hours", lateness_hours)
                # print("check_in_float", check_in_float)
                # print("working_hour_from", working_hour_from)
                tolerance_deducted_hours = schedule_id.tolerance_deducted_minutes / 60
                if lateness_hours >= tolerance_deducted_hours:
                    rec.lateness_deducted_hours = lateness_hours
                else:
                    rec.lateness_deducted_hours = 0.0
            else:
                rec.lateness_deducted_hours = 0.0

    # is_time_off = fields.Boolean(default=False, string='Is Time Off (Approved)',store=True)

    # def _is_time_off_approved(self,technical_attendances):
    #     for rec in technical_attendances:
    #         time_offs = self.env['hr.leave'].search([('employee_id', '=', rec.employee_id.id),('state','=','validate')])
    #         print("time_off", time_offs)
    #         if len(time_offs) > 0:
    #             for time_off in time_offs:
    #                 start_date = time_off.request_date_from
    #                 end_date = time_off.request_date_to
    #                 all_dates = [start_date + timedelta(days=i) for i in range((end_date - start_date).days + 1)]
    #                 print("all_dates:", all_dates)
    #                 if rec.check_in.date() in all_dates and rec.in_mode == 'technical':
    #                     rec.is_time_off = True
    #         else:
    #             rec.is_time_off = False
    @api.depends('worked_hours', 'is_public_holiday')
    def _compute_overtime_hours(self):
        super()._compute_overtime_hours()

        for attendance in self:
            if attendance.is_public_holiday:
                weekday_attendances = attendance.employee_id.resource_calendar_id.attendance_ids.filtered(
                    lambda r: r.dayofweek == str(attendance.check_in.weekday())
                )

                if weekday_attendances:
                    if attendance.employee_id.contract_id.resource_calendar_id.is_day_shift_intersected:
                        work_from = max(weekday_attendances.mapped('hour_from'))
                        work_to = min(weekday_attendances.mapped('hour_to'))
                        hours_worked = (24 - work_from) + work_to
                    else:
                        work_from = min(weekday_attendances.mapped('hour_from'))
                        work_to = max(weekday_attendances.mapped('hour_to'))
                        hours_worked = work_to - work_from

                    attendance.overtime_hours = attendance.worked_hours - hours_worked
                else:
                    attendance.overtime_hours = 0

    @api.depends('first_attendance', 'check_in')
    def _is_public_holiday(self):
        for rec in self:
            if rec.check_in and rec.first_attendance and rec.employee_id.contract_id.resource_calendar_id:
                calendar = rec._get_employee_calendar()
                resource = rec.employee_id.resource_id
                tz = timezone(resource.tz) if not calendar else timezone(calendar.tz)
                check_in_local = rec.check_in.astimezone(tz)
                start = tz.localize(datetime.combine(check_in_local.date(), time.min))
                end = tz.localize(datetime.combine(check_in_local.date(), time.max))
                # print("rec.employee_id.contract_id.resource_calendar_id.id",rec.employee_id.contract_id.resource_calendar_id.id)
                prev_day_attendance = self.env['resource.calendar.leaves'].search(
                    [('date_from', '<=', end),
                     ('date_to', '>=', start),
                     ('resource_id', '=', False),
                     ('calendar_id', '=', rec.employee_id.contract_id.resource_calendar_id.id),
                     ],limit=1)
                # print("comparison", prev_day_attendance)
                if prev_day_attendance:
                    leave_from_local = prev_day_attendance.date_from.astimezone(
                        tz) if prev_day_attendance.date_from else False
                    leave_to_local = prev_day_attendance.date_to.astimezone(tz) if prev_day_attendance.date_to else False
                    if len(prev_day_attendance) > 0 and leave_from_local <= end and leave_to_local >= start:
                        print("prev_day_attendance", prev_day_attendance)
                        rec.is_public_holiday = True
                    else:
                        rec.is_public_holiday = False
                else:
                    rec.is_public_holiday = False

    def detect_absence_state(self, technical_attendances=None):
        if not technical_attendances:
            technical_attendances = self
        for rec in technical_attendances:
            if rec.in_mode == 'technical':
                if rec.employee_id.contract_id.absence == 'no':
                    rec.absence = 'no'
                elif rec.employee_id.contract_id.absence == 'day_day':
                    # check if the previous day of holiday is absence
                    if rec.is_leave:
                        rec.absence = 'no'
                    else:
                        base_day = rec.check_in.date()
                        prev_day = base_day - relativedelta(days=1)
                        start = datetime.combine(prev_day, time.min)
                        end = start + relativedelta(days=1)
                        prev_day_attendance = self.env['hr.attendance'].search(
                            [('employee_id', '=', rec.employee_id.id), ('id', '!=', rec.id), ('check_in', '>=', start),
                             ('check_in', '<', end)], order='check_in asc')
                        if len(prev_day_attendance) > 0:
                            if prev_day_attendance[0].in_mode == 'technical' and prev_day_attendance[0].is_leave:
                                prev_day_two = prev_day - relativedelta(days=1)
                                start_two = datetime.combine(prev_day_two, time.min)
                                end_two = start_two + relativedelta(days=1)
                                prev_day_two_attendance = self.env['hr.attendance'].search_read(
                                    [('employee_id', '=', rec.employee_id.id), ('id', '!=', rec.id),
                                     ('check_in', '>=', start_two),
                                     ('check_in', '<', end_two)], ['in_mode', 'absence'], order='check_in asc')
                                if len(prev_day_two_attendance) > 0 and prev_day_two_attendance[0][
                                    'in_mode'] == 'technical' and prev_day_two_attendance[0]['absence'] == 'day_day':
                                    prev_day_attendance[0].write({'absence': 'day_day'})
                                    rec.absence = 'day_day'
                                else:
                                    rec.absence = 'day_day'
                            else:
                                rec.absence = 'day_day'
                        else:
                            rec.absence = 'day_day'
                elif rec.employee_id.contract_id.absence == 'day_by_day_half':
                    if rec.is_leave:
                        rec.absence = 'no'
                    else:
                        base_day = rec.check_in.date()
                        prev_day = base_day - relativedelta(days=1)
                        start = datetime.combine(prev_day, time.min)
                        end = start + relativedelta(days=1)
                        prev_day_attendance = self.env['hr.attendance'].search(
                            [('employee_id', '=', rec.employee_id.id), ('id', '!=', rec.id), ('check_in', '>=', start),
                             ('check_in', '<', end)], order='check_in asc')
                        # from 26 - to 25
                        if rec.check_in.date().day<26:
                            year_month_start = datetime(rec.check_in.year, rec.check_in.month-1, 26).date()
                            year_month_end = datetime(rec.check_in.year, rec.check_in.month, 25).date()
                        else:
                            year_month_start = datetime(rec.check_in.year, rec.check_in.month, 26).date()
                            year_month_end = datetime(rec.check_in.year, rec.check_in.month+1, 25).date()

                        last_day_absence_status = self.env['hr.attendance'].search_read(
                            [('employee_id', '=', rec.employee_id.id), ('id', '!=', rec.id),
                             ('check_in', '>=', year_month_start),
                             ('check_in', '<=', year_month_end),
                             ('check_in', '<', rec.check_in),
                             ('in_mode', '=', 'technical'),
                             ('is_leave', '=', False),
                             ], ['in_mode', 'absence', 'check_in'], order='check_in desc', limit=1)

                        print("rec.day", rec.check_in)
                        print("last_day_absence_status", last_day_absence_status)
                        if len(prev_day_attendance) > 0:
                            if prev_day_attendance[0].in_mode == 'technical' and prev_day_attendance[0].is_leave:
                                prev_day_two = prev_day - relativedelta(days=1)
                                start_two = datetime.combine(prev_day_two, time.min)
                                end_two = start_two + relativedelta(days=1)
                                prev_day_two_attendance = self.env['hr.attendance'].search_read(
                                    [('employee_id', '=', rec.employee_id.id), ('id', '!=', rec.id),
                                     ('check_in', '>=', start_two),
                                     ('check_in', '<', end_two)], ['in_mode', 'absence'], order='check_in asc')
                                if len(prev_day_two_attendance) > 0 and prev_day_two_attendance[0][
                                    'in_mode'] == 'technical' and prev_day_two_attendance[0]['absence'] in [
                                    'day_by_day_half', 'day_day']:
                                    prev_day_attendance[0].write({'absence': 'day_day'})
                                    rec.absence = 'day_by_day_half'
                                    print("in `1")
                                else:
                                    print("in `2")
                                    if len(last_day_absence_status) > 0 and last_day_absence_status[0][
                                        'in_mode'] == 'technical' and last_day_absence_status[0]['absence'] in [
                                        'day_by_day_half', 'day_day']:
                                        rec.absence = 'day_by_day_half'
                                    else:
                                        rec.absence = 'day_day'
                            elif len(last_day_absence_status) > 0 and last_day_absence_status[0][
                                'in_mode'] == 'technical' and last_day_absence_status[0]['absence'] in [
                                'day_by_day_half', 'day_day']:
                                rec.absence = 'day_by_day_half'
                                print("in 3")
                            else:
                                rec.absence = 'day_day'
                        # elif len(last_day_absence_status) > 0 and last_day_absence_status[0].in_mode == 'technical' and last_day_absence_status[0].absence in ['day_by_day_half', 'day_day']:
                        #     rec.absence = 'day_by_day_half'
                        else:
                            if len(last_day_absence_status) > 0 and last_day_absence_status[0][
                                'in_mode'] == 'technical' and last_day_absence_status[0]['absence'] in [
                                'day_by_day_half', 'day_day']:
                                rec.absence = 'day_by_day_half'
                            else:
                                rec.absence = 'day_day'
                else:
                    rec.absence = 'no'

    def detect_is_timeoff(self, technical_attendances=None):
        if not technical_attendances:
            technical_attendances = self
        for rec in technical_attendances:
            if rec.in_mode == 'technical':
                check_in_date = rec.check_in.date().weekday()
                # print("check_in_date", check_in_date)
                # check if the day is paid time off from working scheduale
                # print("rec.employee_id.contract_id.resource_calendar_id.flexible_hours",rec.employee_id.contract_id.resource_calendar_id.flexible_hours)
                if rec.employee_id.contract_id.resource_calendar_id.flexible_hours:
                    flexible_holidays = rec.employee_id.contract_id.resource_calendar_id.selected_days
                    if check_in_date in flexible_holidays:
                        day_off = True
                    else:
                        # print("in false")
                        day_off = False
                else:
                    #check if night shift
                    if rec.employee_id.contract_id.resource_calendar_id.is_day_shift_intersected:
                        day_off = True if rec.employee_id.contract_id.resource_calendar_id.attendance_ids.filtered(
                            lambda d: d.dayofweek == str(check_in_date) and d.work_entry_type_id.is_leave and d.day_period !='morning') else False
                    else:
                        day_off = True if rec.employee_id.contract_id.resource_calendar_id.attendance_ids.filtered(
                            lambda d: d.dayofweek == str(check_in_date) and d.work_entry_type_id.is_leave) else False
                ################### time off criteria ######################
                ###########################################################
                if day_off:
                    rec.is_leave = True
                else:
                    rec.is_leave = False

    def _compute_color(self):
        for attendance in self:
            if attendance.check_out:
                attendance.color = 1 if attendance.worked_hours > 24 or attendance.out_mode == 'technical' else 0
            else:
                attendance.color = 1 if attendance.check_in < (datetime.today() - timedelta(days=1)) else 10

    def calculate_test_button(self):
        self._calculate_lateness_deducted()
        self._compute_lateness_deducted_hours()
        self._is_public_holiday()
        self._compute_color()
        self._calculate_first_attendance()
        # self._is_time_off_approved()
        self.detect_is_timeoff()
        self.detect_absence_state()
        self._compute_validated_overtime_hours()

    def add_float_hours_to_time(self, base_hours, float_hours):
        total_float_hours = base_hours + float_hours
        hours = int(total_float_hours)
        minutes = int((total_float_hours - hours) * 60)
        if minutes >= 60:
            hours += minutes // 60
            minutes = minutes % 60

        hours = hours % 24

        return time(hours, minutes, 0)

    @api.depends('check_in', 'first_attendance')
    def _calculate_lateness_deducted(self):
        for rec in self:
            schedule_id = rec.employee_id.resource_calendar_id
            if schedule_id.is_day_shift_intersected:
                work_from = max(list(
                    sorted(set(schedule_id.attendance_ids.mapped('hour_from') if schedule_id.attendance_ids else [8]))))
            else:
                work_from = min(list(
                    sorted(set(schedule_id.attendance_ids.mapped('hour_from') if schedule_id.attendance_ids else [8]))))
            # work_from = list(sorted(set(schedule_id.attendance_ids.mapped('hour_from'))))
            # print("work_from", work_from)
            calendar = rec._get_employee_calendar()
            resource = rec.employee_id.resource_id
            tz = timezone(resource.tz) if not calendar else timezone(calendar.tz)
            working_hours = work_from
            # print("working_hours", working_hours)
            if rec.first_attendance:
                if rec.employee_id.contract_id.work_with_attendance and rec.employee_id.contract_id.lateness_policy == 'apply_lateness_rules':
                    """
                                    check approve lateness timeOff Custom hours 
                                    """
                    check_in_local = rec.check_in.astimezone(tz)
                    approved_late_arrival_hours = 0
                    time_offs = self.env['hr.leave'].search([
                        ('employee_id', '=', rec.employee_id.id),
                        ('state', '=', 'validate'),
                        '|',
                        ('request_unit_hours', '=', True),  # Custom hours time off
                        ('request_unit_half', '=', True),  # half day time off
                        ('request_date_from', '=', check_in_local.date()),
                    ])
                    for time_off in time_offs:
                        # Check if time off is on the same day and covers beginning of day
                        if time_off.request_unit_hours:
                            if time_off.request_date_from == check_in_local.date():
                                time_off_start_float = float(time_off.request_hour_from)
                                time_off_end_float = float(time_off.request_hour_to)
                                # If time off starts at or before working hours
                                if time_off_start_float <= work_from:
                                    approved_late_arrival_hours += (time_off_end_float - work_from)
                        elif time_off.request_unit_half:
                            if time_off.request_date_from == check_in_local.date():
                                date_from_tz = time_off.date_from.astimezone(tz)
                                date_to_tz = time_off.date_to.astimezone(tz)

                                time_off_start_float = ((date_from_tz.hour * 60) + date_from_tz.minute) / 60
                                time_off_end_float = ((date_to_tz.hour * 60) + date_to_tz.minute) / 60
                                if round(time_off_start_float, 1) <= work_from:
                                    # Calculate approved late arrival hours
                                    approved_late_arrival_hours += (round(time_off_end_float, 1) - work_from)

                    working_hours = work_from + approved_late_arrival_hours

                    tolerance_quarter_hourly_lateness = schedule_id.lateness_deducted_hourly_quarter
                    tolerance_half_hourly_lateness = schedule_id.lateness_deducted_hourly_half
                    check_in_date = rec.check_in.date()
                    custom_time_quarter_day = rec.add_float_hours_to_time(working_hours,
                                                                          tolerance_quarter_hourly_lateness)
                    custom_time_half_day = rec.add_float_hours_to_time(working_hours, tolerance_half_hourly_lateness)
                    max_check_in_quarter = datetime.combine(check_in_date, custom_time_quarter_day)
                    max_check_in_tz_quarter = tz.localize(max_check_in_quarter)
                    max_check_in_half = datetime.combine(check_in_date, custom_time_half_day)
                    max_check_in_tz_half = tz.localize(max_check_in_half)
                    check_in_tz = rec.check_in.astimezone(tz)
                    if check_in_tz > max_check_in_tz_half:
                        rec.lateness_deducted = 'half_day'
                        continue
                    elif check_in_tz > max_check_in_tz_quarter:
                        rec.lateness_deducted = 'quarter_day'
                        continue
                    else:
                        rec.lateness_deducted = 'none'
                else:
                    rec.lateness_deducted = 'none'
            else:
                rec.lateness_deducted = 'none'

    # def _cron_absence_detection(self):
    #     """
    #     Objective is to create technical attendances on absence days to have negative overtime created for that day
    #     """
    #     number_of_days = 40
    #     # yesterday = datetime.today().replace(hour=0, minute=0, second=0) - relativedelta(days=1)
    #
    #     companies = self.env['res.company'].search([('absence_management', '=', True)])
    #     if not companies:
    #         return
    #
    #     for d in range(1, number_of_days + 1):
    #         technical_attendances_vals = []
    #         day = datetime.today().replace(hour=0, minute=0, second=0) - relativedelta(days=number_of_days - d)
    #         print("day", day)
    #         today = datetime.today()
    #         if today == day:
    #             break
    #
    #         checked_in_employees = self.env['hr.attendance.overtime'].search([('date', '=', day),
    #                                                                           ('adjustment', '=', False)]).employee_id
    #
    #         # print("checked_in_employees", checked_in_employees.mapped("name"))
    #         absent_employees = self.env['hr.employee'].search([('id', 'not in', checked_in_employees.ids),
    #                                                            ('company_id', 'in', companies.ids)])
    #         # print("absent_employees", absent_employees.mapped("name"))
    #
    #         for emp in absent_employees:
    #             schedule_id = emp.contract_id.resource_calendar_id
    #             # print("schedule_id", schedule_id)
    #
    #             work_from = list(sorted(set(schedule_id.attendance_ids.mapped('hour_from'))))
    #             if len(work_from):
    #                 # print("work_from", work_from)
    #                 start_hour = int(work_from[0])
    #             else:
    #                 start_hour = 9
    #
    #             # print("start_hour", start_hour)
    #             local_day_start = pytz.utc.localize(day).astimezone(pytz.timezone(emp._get_tz())) + relativedelta(
    #                 hours=start_hour)
    #
    #             # print("local_day_start", local_day_start)
    #             technical_attendances_vals.append({
    #                 'check_in': local_day_start.strftime('%Y-%m-%d %H:%M:%S'),
    #                 'check_out': (local_day_start + relativedelta(seconds=1)).strftime('%Y-%m-%d %H:%M:%S'),
    #                 'in_mode': 'technical',
    #                 'out_mode': 'technical',
    #                 'employee_id': emp.id
    #             })
    #
    #         # print("technical_attendances_vals", technical_attendances_vals)
    #         technical_attendances = self.env['hr.attendance'].create(technical_attendances_vals)
    #
    #         to_unlink = technical_attendances.filtered(lambda a: a.overtime_hours == 0)
    #
    #         body = _('This attendance was automatically created to cover an unjustified absence on that day.')
    #         for technical_attendance in technical_attendances - to_unlink:
    #             technical_attendance.message_post(body=body)
    #
    #         to_unlink.unlink()
    #
    #         self.env.cr.commit()
    #         self.env.cr.savepoint()
    #         self.env.flush_all()

    def cron_absence_detection(self, department_ids, number_of_days=30, end_date=None):
        """
        Objective is to create technical attendances on absence days to have negative overtime created for that day
        """
        # number_of_days = 20
        # yesterday = datetime.today().replace(hour=0, minute=0, second=0) - relativedelta(days=1)

        # start = tz.localize(datetime.combine(check_in_local.date(), time.min))
        # end = tz.localize(datetime.combine(check_in_local.date(), time.max))
        # print("rec.employee_id.contract_id.resource_calendar_id.id",rec.employee_id.contract_id.resource_calendar_id.id)
        # prev_day_attendance = self.env['resource.calendar.leaves'].search(
        #     [('date_from', '<=', end),
        #      ('date_to', '>=', start),
        #      ('resource_id', '=', False),
        #      ('calendar_id', '=', rec.employee_id.contract_id.resource_calendar_id.id),
        #      ])

        companies = self.env['res.company'].search([('absence_management', '=', True)])
        if not companies:
            return

        # Cathy
        public = self.env['resource.calendar.leaves']

        # TARGET_EMP_ID = 10569  # NEW: limit cron to this employee only
        if end_date is None:
            end_date = datetime.today()
        elif isinstance(end_date, date) and not isinstance(end_date, datetime):
            end_date = datetime.combine(end_date, datetime.min.time())
        for d in range(0, number_of_days + 1):
            technical_attendances_vals = []
            day = end_date.replace(hour=0, minute=0, second=0) - relativedelta(days=number_of_days - d)
            print("day", day)
            today = datetime.today()
            # print("today", today)
            if today.date() == day.date():
                # print("im breaking")
                break

            # CHANGED: only check overtime for the target employee
            # checked_in_employees = self.env['hr.attendance.overtime'].search([
            #     ('date', '=', day),
            #     ('adjustment', '=', False),
            #     ('employee_id', '=', TARGET_EMP_ID),  # NEW
            # ]).employee_id
            tz_name = self.env.user.tz or 'UTC'
            local_tz = timezone(tz_name)

            # Localize day to its timezone, then convert to UTC
            day_local_start = local_tz.localize(
                fields.datetime.combine(day.date(), fields.datetime.min.time())
            )
            day_local_end = local_tz.localize(
                fields.datetime.combine(day.date(), fields.datetime.max.time())
            )

            # Convert to UTC naive datetimes (Odoo stores in UTC)
            day_utc_start = day_local_start.astimezone(utc).replace(tzinfo=None)
            day_utc_end = day_local_end.astimezone(utc).replace(tzinfo=None)
            # pub_days = public.search(
            #         #public date_from               date
            #     [("date_from", "<=", fields.datetime.combine(day.date(), fields.datetime.max.time())),
            #      ("date_to", ">=", fields.datetime.combine(day.date(), fields.datetime.min.time())),
            #      ("resource_id", "=", False)])
            pub_days = public.search([
                ("date_from", "<=", day_utc_end),
                ("date_to", ">=", day_utc_start),
                ("resource_id", "=", False),
            ])


            # old
            # checked_in_employees = self.env['hr.attendance'].search([
            #
            #     ('check_in', '>=', fields.datetime.combine(day.date(), fields.datetime.min.time())),
            #     ('check_in', '<=', fields.datetime.combine(day.date(), fields.datetime.max.time())),
            #     ('department_id', 'in', department_ids.ids),
            # ]
            # ).employee_id
            # _logger.info("min_check_in %s", fields.datetime.combine(day.date(), fields.datetime.min.time()))
            # _logger.info("max_check_out %s", fields.datetime.combine(day.date(), fields.datetime.max.time()))
            user_tz = pytz.timezone(self.env.user.tz or 'UTC')

            start_local = user_tz.localize(
                datetime.combine(day.date(), time.min)
            )
            end_local = user_tz.localize(
                datetime.combine(day.date(), time.max)
            )

            start_utc = start_local.astimezone(pytz.UTC).replace(tzinfo=None)
            end_utc = end_local.astimezone(pytz.UTC).replace(tzinfo=None)
            checked_in_employees = self.env['hr.attendance'].search([
                ('check_in', '>=', start_utc),
                ('check_in', '<=', end_utc),
                ('department_id', 'in', department_ids.ids),
            ]).employee_id


            _logger.info("type(start_utc) %s", type(start_utc))
            _logger.info("type(end_utc) %s", type(end_utc))


            _logger.info("min_check_in utc %s", start_utc)
            _logger.info("max_check_out utc %s", end_utc)

            _logger.info("checked_in_employees %s", checked_in_employees)

            # CHANGED: only consider the target employee, and only if absent
            absent_employees = self.env['hr.employee'].search([
                # ('id', '=', TARGET_EMP_ID),  # NEW
                ('id', 'not in', checked_in_employees.ids),
                ('company_id', 'in', companies.ids),
                ('department_id', 'in', department_ids.ids),
            ])

            for emp in absent_employees:
                if not emp.contract_id.work_with_attendance:
                    continue
                # check if this day is within  contract date
                if emp.contract_id.date_end:
                    if not ( emp.contract_id.date_start <=day.date() <=emp.contract_id.date_end):
                        continue
                else:
                    if emp.contract_id.date_start:
                        if not (emp.contract_id.date_start <= day.date()):
                            continue


                schedule_id = emp.contract_id.resource_calendar_id
                # cathy
                # print(pub_days.mapped("calendar_id"))
                pub_days_schedule = pub_days.filtered(
                    lambda r: (r.calendar_id.id == schedule_id.id or not r.calendar_id))

                if pub_days_schedule:

                    continue

                # end cathy

                if schedule_id.flexible_hours:
                    # check if there are time off for this employee

                    time_off = self.env['hr.leave'].search_fetch([
                        ('employee_id', '=', emp.id),
                        ('state', '=', 'validate'),
                        ('request_date_from', '<=', day.date()),
                        ('request_date_to', '>=', day.date()),
                        ('request_unit_half','=',False),
                        ('request_unit_hours','=',False),
                    ],field_names=['id'])
                    if time_off:
                        print("time_off", time_off.mapped("name"))
                        continue

                    start_hour = 23.9
                    end_hour = 23.91
                else:
                    work_from = list(sorted(set(schedule_id.attendance_ids.mapped('hour_from'))))
                    work_to = list(sorted(set(schedule_id.attendance_ids.mapped('hour_to'))))
                    if len(work_from):
                        # print("work_from", work_from)
                        start_hour = int(
                            max(work_from) if emp.contract_id.resource_calendar_id.is_day_shift_intersected else
                            work_from[
                                0]) + 1

                        end_hour = int(
                            max(work_to) if emp.contract_id.resource_calendar_id.is_day_shift_intersected else work_to[
                                0]) - 1
                    else:
                        start_hour = 9
                        end_hour = 9

                # local_day_start = local_tz.localize(day) + relativedelta(
                #     hours=start_hour)
                if emp.contract_id.resource_calendar_id.is_day_shift_intersected:
                    local_day_start = local_tz.localize(day) + relativedelta(
                        hours=start_hour)
                    print("local_day_start", local_day_start)
                else:
                    local_day_start = local_tz.localize(day) + relativedelta(
                        hours=end_hour)
                # print("local_day_start", local_day_start)
                # naive_dt = datetime.strptime(, '%Y-%m-%dT%H:%M:%S')
                # native_dt=day
                # print("native_dt", native_dt)
                # localized_dt = local_tz.localize(native_dt)
                # print("localized_dt", localized_dt)
                attendance_utc_dt = datetime.strptime(local_day_start.astimezone(utc).strftime('%Y-%m-%d %H:%M:%S'),
                                                      '%Y-%m-%d %H:%M:%S')
                print("attendance_utc_dt", attendance_utc_dt)
                _logger.info("attaendance_technical to be created %s", attendance_utc_dt)
                technical_attendances_vals.append({
                    'check_in': attendance_utc_dt.strftime('%Y-%m-%d %H:%M:%S'),
                    'check_out': (attendance_utc_dt + relativedelta(seconds=1)).strftime('%Y-%m-%d %H:%M:%S'),
                    'in_mode': 'technical',
                    'out_mode': 'technical',
                    'employee_id': emp.id
                })

            technical_attendances = self.env['hr.attendance'].create(technical_attendances_vals)
            print("technical_attendances", technical_attendances.mapped("check_in"))
            self.detect_is_timeoff(technical_attendances)
            # self._is_time_off_approved(technical_attendances)
            self.detect_absence_state(technical_attendances)
            to_unlink = technical_attendances.filtered(lambda a: a.overtime_hours == 0)

            body = _('This attendance was automatically created to cover an unjustified absence on that day.')
            for technical_attendance in technical_attendances - to_unlink:
                technical_attendance.message_post(body=body)

            to_unlink.unlink()

            self.env.cr.commit()
            self.env.cr.savepoint()
            self.env.flush_all()

    @api.depends("check_in", "in_mode")
    def _calculate_first_attendance(self):
        for r in self:
            if r.in_mode == 'manual' and r.check_in:
                r.first_attendance = False
                check_in_date = r.check_in.date()
                day_local_start = local_tz.localize(
                    fields.datetime.combine(r.check_in.date(), fields.datetime.min.time())
                )
                day_local_end = local_tz.localize(
                    fields.datetime.combine(r.check_in.date(), fields.datetime.max.time())
                )
                # Convert to UTC naive datetimes (Odoo stores in UTC)
                day_utc_start = day_local_start.astimezone(utc).replace(tzinfo=None)
                day_utc_end = day_local_end.astimezone(utc).replace(tzinfo=None)

                same_check_in = self.env['hr.attendance'].search(
                    [("employee_id", "=", r.employee_id.id),
                     ('check_in', '>=', fields.datetime.combine(check_in_date, fields.datetime.min.time())),
                     ('check_in', '<=', fields.datetime.combine(check_in_date, fields.datetime.max.time())),
                     ("id", '!=', r.id)], order="check_in asc", limit=1)

                if len(same_check_in):
                    if same_check_in.check_in > r.check_in:
                        # print("same_check_in.check_in > r.check_in:", same_check_in.check_in > r.check_in)
                        r.first_attendance = True
                        # same_check_in.first_attendance = False
                    else:
                        # print("the other is the bigger")
                        same_check_in.first_attendance = True

                        r.first_attendance = False
                else:
                    # print("the only one")
                    r.first_attendance = True
            else:
                r.first_attendance = False
