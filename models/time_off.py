# -*- coding: utf-8 -*-
from odoo import api, fields, models,_
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.addons.resource.models.utils import HOURS_PER_DAY, Intervals
from datetime import timedelta
from pytz import timezone, utc

class TimeOff(models.Model):
    """ This model represents time.off."""
    _inherit = 'hr.leave'
    attendance_required=fields.Boolean(default=True,string='Attendance Required',tracking=True)

    def _get_durations(self, check_leave_type=True, resource_calendar=None):
        """ Off days handling (when the leave type is NOT "Include Weekend"):
            - Flexible employees: the days ticked on the working schedule
              (day_monday ... day_sunday) are not deducted.
            - Other employees: the working schedule lines whose work entry
              type is a leave (is_leave) are off days and are not deducted.
            Custom hours requests (non flexible) count the full requested
            range (request_hour_from -> request_hour_to) instead of only the
            part that falls inside the working schedule. """
        result = super()._get_durations(check_leave_type=check_leave_type, resource_calendar=resource_calendar)
        for leave in self:
            if not leave.date_from or not leave.date_to or not leave.employee_id:
                continue
            calendar = resource_calendar or leave.resource_calendar_id
            hours_per_day = (calendar and calendar.hours_per_day) or HOURS_PER_DAY
            if leave.employee_id.is_flexible:
                if not calendar:
                    continue
                result[leave.id] = leave._get_flexible_durations(calendar, hours_per_day)
                continue
            if calendar and not leave.holiday_status_id.include_weekend:
                off_durations = leave._get_durations_without_off_days(calendar, check_leave_type, hours_per_day)
                if off_durations is not None:
                    result[leave.id] = off_durations
                    continue
            if not leave.request_unit_hours:
                continue
            hours = (leave.date_to - leave.date_from).total_seconds() / 3600
            days = hours / hours_per_day
            result[leave.id] = (days, hours)
        return result

    def _get_durations_without_off_days(self, calendar, check_leave_type, hours_per_day):
        """ Same computation as Odoo core, but the schedule lines whose work
        entry type is a leave (off days) are excluded.
        Returns None when the requested period has no off day lines, so the
        standard result is kept. """
        self.ensure_one()
        resource = self.employee_id.resource_id
        date_from = self.date_from.replace(tzinfo=utc)
        date_to = self.date_to.replace(tzinfo=utc)
        tz = self.env.context.get('employee_timezone')

        attendance_intervals = calendar._attendance_intervals_batch(
            date_from, date_to, resources=resource, tz=tz)[resource.id]
        work_list, off_list = [], []
        for start, stop, meta in attendance_intervals:
            if meta and all(att.work_entry_type_id.is_leave for att in meta):
                off_list.append((start, stop, meta))
            else:
                work_list.append((start, stop, meta))
        if not off_list:
            return None

        work_intervals = Intervals(work_list)
        off_intervals = Intervals(off_list)
        if not self.holiday_status_id.include_public_holidays_in_duration:
            domain = [('time_type', '=', 'leave'),
                      ('company_id', 'in', self.env.companies.ids + self.env.context.get('allowed_company_ids', [])),
                      '|', ('holiday_id', '=', False), ('holiday_id', 'not in', self.ids)]
            leave_intervals = calendar._leave_intervals_batch(
                date_from, date_to, resources=resource, domain=domain, tz=tz)[resource.id]
            work_intervals = work_intervals - leave_intervals
            off_intervals = off_intervals - leave_intervals

        # Custom hours: full requested range minus the off day lines inside it
        if self.request_unit_hours:
            off_hours = sum((stop - start).total_seconds() / 3600 for start, stop, _meta in off_intervals)
            hours = max((self.date_to - self.date_from).total_seconds() / 3600 - off_hours, 0)
            return (hours / hours_per_day, hours)

        hours = sum((stop - start).total_seconds() / 3600 for start, stop, _meta in work_intervals)
        if self.leave_type_request_unit == 'day' and check_leave_type:
            # number of days that still have working time
            days = len({start.date() for start, stop, _meta in work_intervals})
        else:
            days = calendar._get_attendance_intervals_days_data(work_intervals)['days']
        return (days, hours)

    def _get_flexible_public_holiday_dates(self, calendar, date_from, date_to):
        """ Local dates fully/partially covered by a public holiday, unless the
        leave type includes public holidays in the duration. """
        self.ensure_one()
        if self.holiday_status_id.include_public_holidays_in_duration:
            return set()
        tz = timezone(self.employee_id.tz or calendar.tz or 'UTC')
        public_holidays = self.env['resource.calendar.leaves'].search([
            ('resource_id', '=', False),
            ('date_from', '<', self.date_to),
            ('date_to', '>', self.date_from),
            ('calendar_id', 'in', [False, calendar.id]),
            ('company_id', '=', self.company_id.id),
        ])
        dates = set()
        for ph in public_holidays:
            ph_start = utc.localize(ph.date_from).astimezone(tz).date()
            ph_end = utc.localize(ph.date_to).astimezone(tz).date()
            day = max(ph_start, date_from)
            while day <= min(ph_end, date_to):
                dates.add(day)
                day += timedelta(days=1)
        return dates

    def _get_flexible_durations(self, calendar, hours_per_day):
        """ (days, hours) for a flexible employee, skipping the weekly
        holidays ticked on the calendar and public holidays. """
        self.ensure_one()
        date_from = self.request_date_from or self.date_from.date()
        date_to = self.request_date_to or self.date_to.date()
        holiday_weekdays = [] if self.holiday_status_id.include_weekend else calendar.selected_days
        public_holiday_dates = self._get_flexible_public_holiday_dates(calendar, date_from, date_to)

        def is_off(day):
            return day.weekday() in holiday_weekdays or day in public_holiday_dates

        # Custom hours: single day, real requested hours
        if self.request_unit_hours:
            if is_off(date_from):
                return (0, 0)
            hours = (self.date_to - self.date_from).total_seconds() / 3600
            return (hours / hours_per_day, hours)

        # Half day: single day, half of the day
        if self.request_unit_half:
            if is_off(date_from):
                return (0, 0)
            return (0.5, hours_per_day / 2)

        # Full days: count each requested day that is not a holiday
        days = 0
        day = date_from
        while day <= date_to:
            if not is_off(day):
                days += 1
            day += timedelta(days=1)
        return (days, days * hours_per_day)

    def action_validate(self, check_state=True):
        current_employee = self.env.user.employee_id
        leaves = self._get_leaves_on_public_holiday()
        if leaves:
            self.message_post(body="Time of Leaves On out of working Schedule",)
            # raise ValidationError(_('The following employees are not supposed to work during that period:\n %s') % ','.join(
            #     leaves.mapped('employee_id.name')))
        if check_state and any(
                holiday.state not in ['confirm', 'validate1'] and holiday.validation_type != 'no_validation' for holiday in
                self):
            raise UserError(_('Time off request must be confirmed in order to approve it.'))

        self.write({'state': 'validate'})

        leaves_second_approver = self.env['hr.leave']
        leaves_first_approver = self.env['hr.leave']

        for leave in self:
            if leave.validation_type == 'both':
                leaves_second_approver += leave
            else:
                leaves_first_approver += leave

        leaves_second_approver.write({'second_approver_id': current_employee.id})
        leaves_first_approver.write({'first_approver_id': current_employee.id})

        self._validate_leave_request()
        if not self.env.context.get('leave_fast_create'):
            self.filtered(lambda holiday: holiday.validation_type != 'no_validation').activity_update()
        return True