#!/bin/bash

WORKSPACE_NAME="server1_ctr"
WORKSPACE_DIR=$(pwd)

usage() { 
	echo "Usage: $0 [-h]" 1>&2
	echo "  Required environment variables:"
	
	if [ -z "${JAEGER_DIAL_ADDR+x}" ]; then
		echo "    JAEGER_DIAL_ADDR (missing)"
	else
		echo "    JAEGER_DIAL_ADDR=$JAEGER_DIAL_ADDR"
	fi
	if [ -z "${SERVER1_HTTP_BIND_ADDR+x}" ]; then
		echo "    SERVER1_HTTP_BIND_ADDR (missing)"
	else
		echo "    SERVER1_HTTP_BIND_ADDR=$SERVER1_HTTP_BIND_ADDR"
	fi
	if [ -z "${SERVER2_HTTP_DIAL_ADDR+x}" ]; then
		echo "    SERVER2_HTTP_DIAL_ADDR (missing)"
	else
		echo "    SERVER2_HTTP_DIAL_ADDR=$SERVER2_HTTP_DIAL_ADDR"
	fi
		
	exit 1; 
}

while getopts "h" flag; do
	case $flag in
		*)
		usage
		;;
	esac
done


server1_proc() {
	cd $WORKSPACE_DIR
	
	if [ -z "${SERVER2_HTTP_DIAL_ADDR+x}" ]; then
		if ! server2_http_dial_addr; then
			return $?
		fi
	fi

	if [ -z "${JAEGER_DIAL_ADDR+x}" ]; then
		if ! jaeger_dial_addr; then
			return $?
		fi
	fi

	if [ -z "${SERVER1_HTTP_BIND_ADDR+x}" ]; then
		if ! server1_http_bind_addr; then
			return $?
		fi
	fi

	run_server1_proc() {
		
        cd server1_proc
        ./server1_proc --server2.http.dial_addr=$SERVER2_HTTP_DIAL_ADDR --jaeger.dial_addr=$JAEGER_DIAL_ADDR --server1.http.bind_addr=$SERVER1_HTTP_BIND_ADDR &
        SERVER1_PROC=$!
        return $?

	}

	if run_server1_proc; then
		if [ -z "${SERVER1_PROC+x}" ]; then
			echo "${WORKSPACE_NAME} error starting server1_proc: function server1_proc did not set SERVER1_PROC"
			return 1
		else
			echo "${WORKSPACE_NAME} started server1_proc"
			return 0
		fi
	else
		exitcode=$?
		echo "${WORKSPACE_NAME} aborting server1_proc due to exitcode ${exitcode} from server1_proc"
		return $exitcode
	fi
}


run_all() {
	echo "Running server1_ctr"

	# Check that all necessary environment variables are set
	echo "Required environment variables:"
	missing_vars=0
	if [ -z "${JAEGER_DIAL_ADDR+x}" ]; then
		echo "  JAEGER_DIAL_ADDR (missing)"
		missing_vars=$((missing_vars+1))
	else
		echo "  JAEGER_DIAL_ADDR=$JAEGER_DIAL_ADDR"
	fi
	
	if [ -z "${SERVER1_HTTP_BIND_ADDR+x}" ]; then
		echo "  SERVER1_HTTP_BIND_ADDR (missing)"
		missing_vars=$((missing_vars+1))
	else
		echo "  SERVER1_HTTP_BIND_ADDR=$SERVER1_HTTP_BIND_ADDR"
	fi
	
	if [ -z "${SERVER2_HTTP_DIAL_ADDR+x}" ]; then
		echo "  SERVER2_HTTP_DIAL_ADDR (missing)"
		missing_vars=$((missing_vars+1))
	else
		echo "  SERVER2_HTTP_DIAL_ADDR=$SERVER2_HTTP_DIAL_ADDR"
	fi
		

	if [ "$missing_vars" -gt 0 ]; then
		echo "Aborting due to missing environment variables"
		return 1
	fi

	server1_proc
	
	wait
}

run_all
