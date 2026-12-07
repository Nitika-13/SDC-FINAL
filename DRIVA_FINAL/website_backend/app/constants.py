"""Fixed lists and names used across the backend: support types, parent occupation groups, counsellor name pool, working hours."""
OCCUPATIONS = ["Unknown", "Manager / senior official", "Professional", "Technician / associate professional",
               "Clerical worker", "Service or sales worker", "Skilled farmer / fishery worker",
               "Craft or trades worker", "Machine operator / assembler", "Elementary / unskilled worker"]

# what the model needs before it can run (checkpoint C = admission data + semester 1 + semester 2)
MODEL_REQUIRED = [("previous_qualification_percent", "previous qualification %"), ("hostel", "hostel"),
                  ("first_generation", "first-generation status"), ("scholarship", "scholarship status")]

SCHEME_STATUS = {
    "potential_match": "Potential match",
    "conditions_met_based_on_provided_data": "Conditions met based on provided data",
    "not_eligible_based_on_known_rules": "Not eligible based on known rules",
    "insufficient_information": "Insufficient information",
    "scheme_information_unverified": "Scheme information unverified",
}

SUPPORT_TYPES = {
    "acad": "Academic Improvement Plan",
    "time": "General Study Timetable",
    "habit": "Time-Management and Study Habits",
    "schol": "Scholarship and Financial Assistance",
    "comb": "Combined Intervention Plan",
    "prog": "Progress-Based Recommendations",
}

COUNSELLOR_NAMES = ["Dr. Anjali Verma", "Prof. Rohit Kulkarni", "Ms. Sneha Pillai", "Mr. Deepak Reddy", "Dr. Meera Iyer",
                    "Prof. Ravi Kumar", "Ms. Kavya Rao", "Mr. Anil Naidu", "Dr. Lakshmi Pillai", "Prof. Suresh Goud",
                    "Mrs. Divya Nair", "Mr. Vikram Joshi", "Dr. Harini Bhat", "Prof. Kiran Reddy", "Ms. Swathi Das",
                    "Mr. Naveen Patel", "Dr. Pooja Menon", "Prof. Arjun Sharma", "Ms. Tanvi Desai", "Mr. Rohan Gupta"]
AVAILABILITY = ["Mon-Fri 10:00-16:00", "Mon-Wed 09:30-15:30", "Tue-Sat 11:00-17:00"]
MAX_STUDENTS = 15

# the states and union territories a college can be in (the AI is only ever given one of these names, never free text)
STATES = ["Andhra Pradesh", "Arunachal Pradesh", "Assam", "Bihar", "Chhattisgarh", "Goa", "Gujarat", "Haryana", "Himachal Pradesh", "Jharkhand",
          "Karnataka", "Kerala", "Madhya Pradesh", "Maharashtra", "Manipur", "Meghalaya", "Mizoram", "Nagaland", "Odisha", "Punjab", "Rajasthan",
          "Sikkim", "Tamil Nadu", "Telangana", "Tripura", "Uttar Pradesh", "Uttarakhand", "West Bengal", "Delhi", "Jammu and Kashmir", "Ladakh",
          "Puducherry", "Chandigarh", "Andaman and Nicobar Islands", "Dadra and Nagar Haveli and Daman and Diu", "Lakshadweep"]
