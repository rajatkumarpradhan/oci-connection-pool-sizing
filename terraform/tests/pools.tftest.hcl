# The provider is mocked, so the plan runs without credentials or a tenancy.
mock_provider "oci" {}

variables {
  tenancy_ocid   = "ocid1.tenancy.oc1..aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
  region         = "ap-mumbai-1"
  compartment_id = "ocid1.compartment.oc1..aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
}

run "plans_a_database_with_an_alarm" {
  command = plan

  assert {
    condition     = oci_database_autonomous_database.this.db_name == "orders"
    error_message = "the database keeps the default name."
  }

  assert {
    condition     = output.usable_sessions == 1080
    error_message = "1200 sessions with 120 reserved leaves 1080."
  }

  assert {
    condition     = output.alarm_threshold == 864
    error_message = "the alarm fires at 80% of the usable sessions."
  }
}

run "a_full_session_budget_moves_the_alarm" {
  command = plan

  variables {
    reserved_sessions = 0
  }

  assert {
    condition     = output.usable_sessions == 1200
    error_message = "with nothing reserved every session is usable."
  }

  assert {
    condition     = output.alarm_threshold == 960
    error_message = "80% of 1200 is 960."
  }
}

run "a_database_name_with_a_dash_is_refused" {
  command = plan

  variables {
    db_name = "orders-db"
  }

  expect_failures = [var.db_name]
}

run "zero_compute_is_refused" {
  command = plan

  variables {
    compute_count = 0
  }

  expect_failures = [var.compute_count]
}

run "storage_below_twenty_gb_is_refused" {
  command = plan

  variables {
    data_storage_size_in_gb = 10
  }

  expect_failures = [var.data_storage_size_in_gb]
}

run "a_database_with_too_few_sessions_is_refused" {
  command = plan

  variables {
    max_sessions = 50
  }

  expect_failures = [var.max_sessions]
}

run "a_reservation_that_uses_every_session_is_refused" {
  command = plan

  variables {
    max_sessions      = 400
    reserved_sessions = 400
  }

  expect_failures = [oci_database_autonomous_database.this]
}

run "an_alarm_fraction_above_one_is_refused" {
  command = plan

  variables {
    alarm_at_utilization = 1.5
  }

  expect_failures = [var.alarm_at_utilization]
}

run "a_compartment_that_is_not_an_ocid_is_refused" {
  command = plan

  variables {
    compartment_id = "platform"
  }

  expect_failures = [var.compartment_id]
}
