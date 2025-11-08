import json
import os
import re
import requests
from urllib.parse import urlparse

import frappe
from frappe.frappeclient import FrappeClient
from frappe.utils import get_datetime, get_system_timezone
from pytz import timezone, utc
from google.oauth2 import service_account
import google.auth.transport.requests

from raven.utils import get_channel_members


def send_notification_for_message(message):
	print("666666666666666666666666666666666666",message)
	"""
	Send a push notification for a message.

	This is called in the "after_response" hook for user initiated requests.
	"""

	raven_settings = frappe.get_cached_doc("Raven Settings")

	if raven_settings.push_notification_service == "Raven":
		send_push_notification_via_raven_cloud(message, raven_settings)

		return

	channel_doc = frappe.get_cached_doc("Raven Channel", message.channel_id)
	if channel_doc.is_direct_message and not channel_doc.is_self_message:
		message.send_notification_for_direct_message()

	else:
		message.send_notification_for_channel_message()


def send_push_notification_via_raven_cloud(message, raven_settings):
	"""
	Send a push notification via the Raven Cloud API
	"""
	channel_doc = frappe.get_cached_doc("Raven Channel", message.channel_id)

	if channel_doc.is_self_message:
		return

	try:

		channel_members = get_channel_members(message.channel_id)

		users = []

		# Loop over the channel members and add the users who have subscribed to push notifications
		for member in channel_members.values():
			if member.get("allow_notifications"):
				users.append(member.get("user_id"))

		if not users:
			return

		mentions = [user.get("user") for user in message.mentions]

		replied_to = None

		if message.linked_message:
			replied_message_details = message.replied_message_details

			if isinstance(replied_message_details, str):
				replied_message_details = json.loads(message.replied_message_details)

			replied_to = replied_message_details.get("owner")

		mentioned_users = []
		replied_users = []
		final_users = []

		# If this is a bot message, then we should not filter out the push tokens of the message owner since we need to send the notification to the owner as well (it's coming from the bot)
		if not message.is_bot_message:
			# Filter out the push tokens of the message owner
			users = [user for user in users if user != message.owner]

		for user in users:
			if user == replied_to:
				replied_users.append(user)
			elif user in mentions:
				mentioned_users.append(user)
			else:
				final_users.append(user)

		# We now need to construct the payload for the push notification

		if not mentioned_users and not replied_users and not final_users:
			return

		messages = []

		channel_name = f" in #{channel_doc.channel_name}"

		if channel_doc.is_thread:
			channel_name = " in thread"

		if channel_doc.is_direct_message:
			channel_name = ""

		content = message.get_notification_message_content()

		message_owner, message_owner_image = message.get_message_owner_details()

		workspace = "" if channel_doc.is_dm_thread else channel_doc.workspace

		url = frappe.utils.get_url() + "/raven/"
		if workspace:
			url += f"{workspace}/"
		else:
			url += "channels/"

		if channel_doc.is_thread:
			url += f"thread/{channel_doc.name}/"
		else:
			url += f"{channel_doc.name}/"

		image = get_image_absolute_url(message_owner_image)

		data = {
			"base_url": frappe.utils.get_url(),
			"message_url": url,
			"sitename": frappe.local.site,
			"message_id": message.name,
			"channel_id": message.channel_id,
			"raven_message_type": message.message_type,
			"channel_type": "DM" if channel_doc.is_direct_message else "Channel",
			"content": message.content,
			"from_user": message.owner,
			"type": "New message",
			"is_thread": "1" if channel_doc.is_thread else "0",
			"creation": get_milliseconds_since_epoch(message.creation),
			"image": image if image else "",
		}
		print("777777777777777777777777777777777777",data)
		if replied_users:
			messages.append(
				{
					"users": replied_users,
					"notification": {"title": f"{message_owner} replied{channel_name}", "body": content},
					"data": data,
					"tag": message.channel_id,
					"click_action": url,
					"image": image,
				}
			)
		print("888888888888888888888888888888888888",messages)

		if mentioned_users:
			messages.append(
				{
					"users": mentioned_users,
					"notification": {"title": f"{message_owner} mentioned you{channel_name}", "body": content},
					"data": data,
					"tag": message.channel_id,
					"click_action": url,
					"image": image,
				}
			)
		print("999999999999999999999999999999999999",messages)
		if final_users:
			messages.append(
				{
					"users": final_users,
					"notification": {"title": f"{message_owner}{channel_name}", "body": content},
					"data": data,
					"tag": message.channel_id,
					"click_action": url,
					"image": image,
				}
			)
		print("101010101010101010101010101010101010",messages)
		make_post_call_for_notification(messages, raven_settings)

	except Exception as e:
		frappe.log_error(title="Raven Cloud Push Notification Error")


def get_access_token(json_keyfile_path):
	"""
	Get access token from Firebase service account credentials
	"""
	print("333",json_keyfile_path)
	credentials = service_account.Credentials.from_service_account_file(
		json_keyfile_path, scopes=["https://www.googleapis.com/auth/firebase.messaging"]
	)
	request = google.auth.transport.requests.Request()
	credentials.refresh(request)
	return credentials.token


def convert_message(message):
	"""
	Remove HTML elements from string
	"""
	if not message:
		return message
	CLEANR = re.compile('<.*?>')
	cleanmessage = re.sub(CLEANR, "", message)
	return cleanmessage


def push_notification_to_device(device_token, title, body, data, firebase_url, access_token):
	"""
	Send push notification to a single device via Firebase Cloud Messaging
	"""
	# Clean HTML from title and body
	if title:
		title = convert_message(title)
	if body:
		body = convert_message(body)

	# Prepare the FCM message body
	fcm_body = {
		"message": {
			"token": device_token,
			"notification": {
				"body": body,
				"title": title
			},
			"data": {str(k): str(v) for k, v in data.items()} if data else {}
		}
	}
	print("121212121212121212121212121212121212",fcm_body)
	headers = {
		'Authorization': 'Bearer ' + access_token,
		"Content-Type": "application/json; UTF-8"
	}

	# Send the request to FCM
	response = requests.post(url=firebase_url, data=json.dumps(fcm_body), headers=headers)
	return response


def make_post_call_for_notification(messages, raven_settings):
	"""
	Make a post call to Firebase to send push notifications
	"""
	print("111111111111111111111111111111111111",messages)
	
	# Get Firebase settings from SFA Settings (as per user's code)
	# try:
	firebase_url = frappe.db.get_value("Firebase Settings", "Firebase Settings", "firebase_url")
	file_name = frappe.db.get_value("Firebase Settings", "Firebase Settings", "file_name")
	print("11",firebase_url,file_name)
	# except Exception:
		# frappe.log_error("Failed to get Firebase settings from Firebase Settings")
		# return

	if not firebase_url or not file_name:
		print("131313131313131313131313131313131313",firebase_url,file_name)
		frappe.log_error("Firebase URL or file name not configured in Firebase Settings")
		return

	# Get the absolute path of the current file
	current_file_path = os.path.abspath(__file__)
	current_dir = os.path.dirname(current_file_path)
	
	# Construct the path to the JSON file
	json_file_path = os.path.join(current_dir, '..', file_name)
	json_keyfile_path = os.path.abspath(json_file_path)
	
	# Get the access token
	# try:
	
	access_token = get_access_token(json_keyfile_path)
	print("222",access_token)
	# # except Exception as e:
	# 	frappe.log_error(f"Failed to get Firebase access token: {str(e)}")
	# 	return

	# Process each message group
	for message_group in messages:
		print("141414141414141414141414141414141414",message_group)
		users = message_group.get("users", [])
		notification = message_group.get("notification", {})
		data = message_group.get("data", {})
		
		title = notification.get("title", "")
		body = notification.get("body", "")
		
		# Get FCM tokens for all users in this group
		for user_id in users:
			# Get all FCM tokens for this user
			fcm_tokens = frappe.db.get_all(
				"Raven Push Token",
				filters={"user": user_id},
				fields=["fcm_token"]
			)
			
			# Send notification to each device token
			for token_data in fcm_tokens:
				device_token = token_data.get("fcm_token")
				if device_token:
					push_notification_to_device(
						device_token=device_token,
						title=title,
						body=body,
						data=data,
						firebase_url=firebase_url,
						access_token=access_token
					)
					# except Exception as e:
					# 	frappe.log_error(f"Failed to send push notification to user {user_id}: {str(e)}")


# The below functions are used to send push notifications via the Frappe Push Notification Service


def send_notification_to_user(user_id, title, message, data=None, user_image_path=None):
	"""
	Send a push notification to a user
	"""

	try:
		from frappe.push_notification import PushNotification

		push_notification = PushNotification("raven")

		if data is None:
			data = {"base_url": frappe.utils.get_url(), "sitename": frappe.local.site}
		else:
			data["base_url"] = frappe.utils.get_url()
			data["sitename"] = frappe.local.site

		if push_notification.is_enabled():
			icon_url = get_image_absolute_url(user_image_path)
			link = None
			if data.get("channel_id"):
				link = frappe.utils.get_url() + "/raven/channel/" + data.get("channel_id", "")
			push_notification.send_notification_to_user(
				user_id=user_id, title=title, body=message, icon=icon_url, data=data, link=link
			)
	except ImportError:
		# push notifications are not supported in the current framework version
		pass
	except Exception:
		frappe.log_error("Failed to send push notification")


def send_notification_to_topic(channel_id, title, message, data=None, user_image_path=None):
	"""
	Send a push notification to a channel
	"""

	try:
		from frappe.push_notification import PushNotification

		push_notification = PushNotification("raven")

		if data is None:
			data = {"base_url": frappe.utils.get_url(), "sitename": frappe.local.site}
		else:
			data["base_url"] = frappe.utils.get_url()
			data["sitename"] = frappe.local.site

		if push_notification.is_enabled():
			icon_url = get_image_absolute_url(user_image_path)
			link = None
			if data.get("channel_id"):
				link = frappe.utils.get_url() + "/raven/channel/" + data.get("channel_id", "")
			push_notification.send_notification_to_topic(
				topic_name=channel_id, title=title, body=message, icon=icon_url, data=data, link=link
			)
	except ImportError:
		# push notifications are not supported in the current framework version
		pass
	except Exception:
		frappe.log_error("Failed to send push notification")


def subscribe_user_to_topic(channel_id, user_id):
	"""
	Subscribe a user to a topic (channel name)
	"""
	notification_service = frappe.db.get_single_value("Raven Settings", "push_notification_service")

	if notification_service == "Raven":
		return

	try:
		from frappe.push_notification import PushNotification

		push_notification = PushNotification("raven")

		if push_notification.is_enabled():
			push_notification.subscribe_topic(user_id=user_id, topic_name=channel_id)
	except ImportError:
		# push notifications are not supported in the current framework version
		pass
	except Exception:
		frappe.log_error("Failed to subscribe user to channel")


def unsubscribe_user_to_topic(channel_id, user_id):
	"""
	Unsubscribe a user to a topic (channel name)
	"""
	notification_service = frappe.db.get_single_value("Raven Settings", "push_notification_service")

	if notification_service == "Raven":
		return

	try:
		from frappe.push_notification import PushNotification

		push_notification = PushNotification("raven")

		if push_notification.is_enabled():
			push_notification.unsubscribe_topic(user_id=user_id, topic_name=channel_id)
	except ImportError:
		# push notifications are not supported in the current framework version
		pass
	except Exception:
		frappe.log_error("Failed to unsubscribe user to channel")


def get_image_absolute_url(image_path):
	if not image_path:
		return None

	if image_path.startswith("/"):
		return frappe.utils.get_url() + image_path
	else:
		return image_path


def get_milliseconds_since_epoch(timestamp: str) -> str:
	"""
	Returns the milliseconds since epoch for a given timestamp
	"""
	datetime_obj = get_datetime(timestamp)

	# Localize the datetime object to system timezone
	time_zone = get_system_timezone()
	system_datetime = timezone(time_zone).localize(datetime_obj)

	# Convert the system datetime to UTC
	utc_datetime = system_datetime.astimezone(utc)

	# Get the timestamp in milliseconds since epoch for the UTC datetime
	seconds_since_epoch = utc_datetime.timestamp()
	return str(seconds_since_epoch * 1000)
